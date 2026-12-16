#!/usr/bin/env bash
# Manual operator opt-in, from the project checkout.
set -euo pipefail
umask 077
revision=$(git rev-parse --verify "${1:?reviewed revision}^{commit}")
git merge-base --is-ancestor "$revision" origin/main
base="$HOME/.local/state/almost-reasonable-pilot"
exec 9>"$base/threads-install.lock"
flock -n 9
python3 - "$revision" "${2:?account}" "${3:?--publish-and-reply}" "${4:-}" <<'PY'
from pathlib import Path
import json, os, sqlite3, subprocess, sys, tempfile, time
rev, account, permission, extra = sys.argv[1:]
if permission != "--publish-and-reply" or extra not in ("", "--x-search"):
    sys.exit("Explicit publication permission required")
base = Path.home()/".local/state/almost-reasonable-pilot"
journal = base/"journal"
tokens = base/"threads"
if json.loads((tokens/"credentials.json").read_text())["account"] != account:
    sys.exit("Unexpected account")
prefix = "almost-reasonable-habitat-"
agent, chat, reader = [prefix+s for s in ("project","chat","threads")]
cf = "almost-reasonable-cloudflared-1"
image = "almost-reasonable-habitat:live-"+rev[:12]

def docker(*args):
    return subprocess.check_output(["docker",*args],text=True).strip()

def inspect(name,field):
    return docker("inspect","-f","{{"+field+"}}",name)

def running(c):
    return inspect(c,".State.Running")=="true"

names = docker("ps","-a","--format","{{.Names}}").splitlines()
# Persist identifiers before renaming anything. Only this transaction's
# replacements may be removed during a restart after a hard interruption.
manifest=base/"install.json"
def save(record):
    temp=base/"install.json.tmp"
    with temp.open("w") as stream:
        json.dump(record,stream)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(manifest)

if manifest.exists():
    record=json.loads(manifest.read_text())
    for name,old in record["old"].items():
        if name not in (agent, chat, reader): sys.exit("Unexpected install entry")
        prev=name+"-previous"
        if prev in names and inspect(prev,".Id")!=old:
            sys.exit("Unexpected previous container "+name)
        if record["committed"]:
            if prev in names: docker("rm",prev)
            continue
        if prev in names:
            if name in names:
                if inspect(name,'index .Config.Labels "ar.install"')!=record["transaction"]:
                    sys.exit("Unexpected replacement "+name)
                docker("rm","-f",name)
            docker("rename",prev,name)
        elif name not in names or inspect(name,".Id")!=old:
            sys.exit("Missing original "+name)
        if not running(name): docker("start",name)
    manifest.unlink()
    print("Recovered interrupted install",flush=True)
    names = docker("ps","-a","--format","{{.Names}}").splitlines()

for name in (agent, chat, reader):
    if not running(name) or name+"-previous" in names:
        sys.exit("Check container "+name)
if inspect(agent,".Config.Image")==image:
    sys.exit("Already live. No changes.")
chat_cmd=json.loads(inspect(chat,"json .Config.Cmd"))
if "app.private_web.habitat" not in chat_cmd:
    sys.exit("Unexpected chat command")
host=chat_cmd[chat_cmd.index("--host")+1]
with tempfile.TemporaryDirectory() as work:
    src=subprocess.check_output(["git","archive",rev,"app"])
    subprocess.run(["tar","-x","-C",work],input=src,check=True)
    Path(work,"Dockerfile").write_text("""FROM almost-reasonable-habitat:project
WORKDIR /opt/habitat-live
COPY --chmod=755 app /opt/habitat-live/app
RUN python -B -c "import app.habitat_live, app.private_web.habitat"
""")
    subprocess.run(["docker","build","-q","-t",image,work],check=True)
root="/var/lib/habitat/journal"
activation="/run/habitat-config/activation.json"
common=["--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
        "--log-opt","max-size=1m","--log-opt","max-file=2"]
worker=common+["--user",inspect(agent,".Config.User"),"--volumes-from",inspect(agent,".Id")]
web=common+["--user",inspect(chat,".Config.User"),"--network","container:"+cf,
            "--mount",f"type=bind,src={journal},dst=/data/journal",
            "--mount",f"type=bind,src={base}/chat,dst=/data/auth"]
bridge=common+["--user",f"{os.getuid()}:{os.getgid()}",
               "--mount",f"type=bind,src={journal},dst=/data/journal",
               "--mount",f"type=bind,src={tokens},dst=/data/threads"]
if extra:
    x=base/"x-token"
    if not x.is_file() or x.is_symlink() or x.stat().st_mode & 0o077 or x.stat().st_uid!=os.getuid() or not x.stat().st_size:
        sys.exit("Check private x-token")
    bridge+=["--mount",f"type=bind,src={x},dst=/run/x-token,readonly"]
report=json.loads(docker("run","--rm","--network","none",*worker,image,
    "python","-B","-m","app.habitat_observe",root,"--config",activation,"--project-budget"))
if report.get("preflight")!="local_only":
    sys.exit("Check agent activation")
print("Next wake UTC",report["next_wake_utc"],flush=True)
setup="""from app.habitat_live import check,watch,Live,Path,datetime,UTC
h=Live('/data/journal')
p=Path('/data/threads/credentials.json')
"""
probe="""import http.client,time,sys
for _ in range(20):
    try:
        for path,code in [('/login',200),('/api/history',401),('/assets/chat.js',200)]:
            c=http.client.HTTPConnection('127.0.0.1',8790,timeout=3)
            c.request('GET',path,headers={'Host':sys.argv[1]})
            r=c.getresponse()
            body=r.read()
            c.close()
            if r.status!=code or (path.endswith('.js') and b'findEntry' not in body):
                sys.exit('Check chat')
        break
    except OSError:
        time.sleep(.5)
else: sys.exit('Chat unavailable')
"""
record=dict(old={name:inspect(name,".Id") for name in (reader,chat,agent)},transaction=os.urandom(16).hex(),committed=False)
save(record)
previous=[]
created=[]
def retire(name):
    docker("rename",name,name+"-previous")
    previous.append(name)
    docker("stop","-t","50",name+"-previous")
def start(name,opts,*cmd):
    ident=docker("create","--restart","unless-stopped","--name",name,"--label","ar.install="+record["transaction"],*opts,image,*cmd)
    created.append(ident)
    docker("start",ident)
try:
    retire(reader)
    print(docker("run","--rm",*bridge,image,"python","-B","-c",setup+"print(check(h,p,datetime.now(UTC)))"),flush=True)
    retire(chat)
    start(chat,web,*chat_cmd)
    docker("run","--rm","--network","container:"+cf,image,"python","-B","-c",probe,host)
    mutex=sqlite3.connect((journal/"mutex.sqlite").as_uri()+"?mode=rw",uri=True,timeout=160)
    try:
        mutex.execute("BEGIN IMMEDIATE")
        retire(agent)
    finally:
        mutex.close()
    start(reader,bridge,"python","-B","-c",setup+"watch(h,p)")
    start(agent,worker,"python","-B","-c","from app.habitat_live import run; import sys; run(sys.argv[1], sys.argv[2], bool(sys.argv[3]))",root,activation,extra)
    time.sleep(4)
    if not all(running(c) for c in previous):
        sys.exit("Startup failed")
except BaseException:
    for ident in reversed(created):
        docker("rm","-f",ident)
    for name in reversed(previous):
        docker("rename",name+"-previous",name)
        if not running(name): docker("start",name)
    manifest.unlink()
    raise
record["committed"]=True
save(record)
for name in previous:
    docker("rm",name+"-previous")
manifest.unlink()
print("Live. Shared memory, search and Threads enabled. X API:",bool(extra))
PY
