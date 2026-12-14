#!/usr/bin/env bash
# Run from the project checkout. No changes to the agent, chat or tunnel.
set -euo pipefail
umask 077
revision=$(git rev-parse --verify "${1:?pass reviewed commit}^{commit}")
account=${2:?pass expected Threads username}
git merge-base --is-ancestor "$revision" origin/main
base="$HOME/.local/state/almost-reasonable-pilot"
test -s "$base/journal/lab.sqlite"
name=almost-reasonable-habitat-threads
worker=almost-reasonable-habitat-project
image=$(docker inspect -f '{{.Image}}' "$worker")
test "$(docker inspect -f '{{.State.Running}}' "$worker")" = true
exec 9>"$base/threads-install.lock"
flock -n 9
if docker inspect "$name" >/dev/null 2>&1; then
    echo "Reader exists. No changes."
    docker logs --tail 2 "$name"
    exit 0
fi
python3 - "$base" "$account" <<'PY'
from datetime import datetime, timezone
from pathlib import Path
import json, os, stat, sys, tempfile
state = Path(sys.argv[1]) / "threads"
state.mkdir(mode=0o700, exist_ok=True)
def secure(path):
    info=path.lstat()
    if stat.S_ISLNK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        sys.exit("Check private file ownership and mode")
secure(state)
dest=state/"credentials.json"
if dest.is_symlink():
    sys.exit("Unexpected credentials link")
if dest.exists():
    secure(dest)
    if json.loads(dest.read_text())["account"]!=sys.argv[2]:
        sys.exit("Unexpected account")
else:
    def field(name):
        p=Path.home()/"almost-reasonable"/"secrets"/name
        secure(p)
        return p.read_text().strip()
    record=dict(token=field("threads_access_token"),uid=field("threads_user_id"),
                expires=field("threads_token_expires_at"),account=sys.argv[2],
                since=datetime.now(timezone.utc).isoformat())
    with tempfile.NamedTemporaryFile("w", dir=state,delete=False) as f:
        json.dump(record,f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,dest)
PY
release="$base/threads-src-$revision"
if [[ ! -d "$release" ]]; then
    stage=$(mktemp -d "$base/.threads-XXXXXXXX")
    git archive "$revision" app | tar -x -C "$stage"
    mv -T "$stage" "$release"
fi
opts=(--read-only --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges
    --mount "type=bind,src=$release/app,dst=/web/app,readonly"
    --mount "type=bind,src=$base/journal,dst=/data/journal"
    --mount "type=bind,src=$base/threads,dst=/data/threads" --workdir /web)
cmd=("$image" python -B -m app.habitat_feed /data/journal /data/threads/credentials.json)
echo "Checking profile, conversations and mentions"
docker run --rm "${opts[@]}" "${cmd[@]}"
docker run -d --name "$name" --restart unless-stopped --log-opt max-size=1m --log-opt max-file=2 \
    "${opts[@]}" "${cmd[@]}" --watch
echo "Reader started. No publication."
