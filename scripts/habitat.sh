#!/usr/bin/env bash
# Run from the checked-out almost-reasonable directory, inside the Python 3.12 venv.
set -euo pipefail
umask 077
test -f app/habitat_cli.py || { echo "Run from almost-reasonable checkout" >&2; exit 2; }
export PYTHONUTF8=1
base="${AR_HOME:-$HOME/.local/state/almost-reasonable-pilot}"
root="$base/journal"
chatdb="$base/chat/auth.sqlite"
ownerdb="$base/owner/auth.sqlite"
pilot() { python -m app.habitat_cli "$root" "$@"; }
preflight() { python -m app.habitat_observe "$root" --config "${AR_CONFIG:?Set AR_CONFIG to the protected activation JSON}"; }
case "${1:-help}" in
  demo)
    workspace="$(mktemp -d)"
    echo "Temporary demo in $workspace"
    python -m app.habitat_cli "$workspace/journal" create
    printf '%s\n' '{"action":"no_action","text":"","reason":"Synthetic pause","based_on":["TRIGGER"],"question_key":null,"updates":[],"wake_minutes":0}' > "$workspace/pause.json"
    python -m app.habitat_cli "$workspace/journal" tick --fixture "$workspace/pause.json"
    python -m app.habitat_cli "$workspace/journal" status
    ;;
  verify)
    for file in app/{blind_assessment,habitat_views,habitat_observe,habitat_threads,habitat_world}.py \
                app/private_web/habitat.{py,html,css,js} acceptance/habitat_replay.py \
                tests/test_blind_assessment.py tests/test_habitat.py \
                tests/test_habitat_{browser,cli,http,launch,observe,replay,threads,views,world}.py; do
      if [[ ! -f "$file" ]]; then
        echo "Incomplete pilot checkout: missing $file. Update main before verification." >&2
        exit 3
      fi
    done
    python -m pytest -q tests/test_habitat*.py tests/test_blind_assessment.py
    for stage in normal before after lost; do
      python -m acceptance.habitat_replay --fault "$stage"
    done
    ;;
  init)
    mkdir -p "$base"
    pilot create
    ;;
  archive)
    pilot inherit "${AR_SNAPSHOT:?Set AR_SNAPSHOT to a trusted Threads snapshot}" "${AR_ACCOUNT:?Set AR_ACCOUNT to the account reference}"
    pilot status
    ;;
  accounts)
    mkdir -p "$base/chat" "$base/owner"
    python -m app.private_web.cli provision --auth-db "$chatdb" --username first --participant-id a
    python -m app.private_web.cli provision --auth-db "$chatdb" --username second --participant-id b
    python -m app.private_web.cli provision --auth-db "$ownerdb" --username control --participant-id operator
    ;;
  chat|owner)
    : "${AR_CHAT_HOST:?Set AR_CHAT_HOST}" "${AR_OWNER_HOST:?Set AR_OWNER_HOST}"
    [[ "${AR_CHAT_HOST,,}" != "${AR_OWNER_HOST,,}" ]] || { echo "Use distinct hosts" >&2; exit 2; }
    if [[ "$1" == chat ]]; then
      exec python -m app.private_web.habitat "$root" "$chatdb" --host "$AR_CHAT_HOST" --port 8790
    fi
    exec python -m app.private_web.habitat "$root" "$ownerdb" --host "$AR_OWNER_HOST" --owner --port 8791
    ;;
  status|stop|resume) pilot "$1" ;;
  report) python -m app.habitat_observe "$root" ;;
  preflight) preflight ;;
  tick|run)
    [[ "${2:-}" == --allow-paid ]] || { echo "Paid activation requires --allow-paid" >&2; exit 2; }
    opts=()
    if [[ $# -gt 2 ]]; then
      [[ "$1" == run && "$3" == --allow-wikipedia && $# == 3 ]] || exit 2
      opts+=(--allow-wikipedia)
    fi
    preflight
    exec python -m app.habitat_cli "$root" "$1" --config "$AR_CONFIG" --allow-paid "${opts[@]}"
    ;;
  receive)
    python -m app.habitat_threads "$root" "${AR_SNAPSHOT:?}" "${AR_ACCOUNT:?}" "${AR_SINCE:?ISO timestamp with time zone required}"
    ;;
  help) echo "demo | verify | init | archive | accounts | chat | owner | status | report | preflight | tick --allow-paid | run --allow-paid [--allow-wikipedia] | receive | stop | resume" ;;
  *) echo "Unknown command" >&2; exit 2 ;;
esac
