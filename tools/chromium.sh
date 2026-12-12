#!/usr/bin/env bash
# Usage: tools/chromium.sh N/K /absolute/fresh/directory
# Serves the prebuilt offline terminal on loopback and runs one Playwright
# Chromium shard against it. The directory must not exist; it receives
# report.json only after successful teardown (otherwise playwright.json if
# available), terminal.log, test-results/ and the backend's private state/.
# CHROMIUM_PORT (default 8000) selects the backend port and
# UV_PROJECT_ENVIRONMENT (absolute, default <repo>/.venv) the Python runtime.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

fail() {
    printf 'chromium.sh: %s\n' "$*" >&2
    exit 2
}

(( $# == 2 )) || fail 'usage: tools/chromium.sh N/K /absolute/fresh/directory'
SHARD=$1
OUT=$2
shard_pattern='^([1-9][0-9]*)/([1-9][0-9]*)$'
[[ $SHARD =~ $shard_pattern ]] && (( BASH_REMATCH[1] <= BASH_REMATCH[2] )) \
    || fail "shard must be N/K with 1 <= N <= K, got '$SHARD'"
[[ $OUT == /* ]] || fail "output directory must be absolute, got '$OUT'"

PORT=${CHROMIUM_PORT:-8000}
port_pattern='^[1-9][0-9]{0,4}$'
[[ $PORT =~ $port_pattern ]] && (( PORT <= 65535 )) || fail "CHROMIUM_PORT must be 1..65535, got '$PORT'"

export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-$ROOT/.venv}"
[[ $UV_PROJECT_ENVIRONMENT == /* ]] || fail "UV_PROJECT_ENVIRONMENT must be absolute, got '$UV_PROJECT_ENVIRONMENT'"
PYTHON="$UV_PROJECT_ENVIRONMENT/bin/python"
[[ -x $PYTHON ]] || fail "no Python at $PYTHON; synchronize the locked environment"

for name in PLAYWRIGHT_BASE_URL PLAYWRIGHT_RECORDING_SOURCE_ID PLAYWRIGHT_RECORDING_INSTRUMENT_ID \
    PR8_PYTHON PR9_PYTHON LOB_INTELLIGENCE_ROOT; do
    [[ -z ${!name+set} ]] || fail "$name must be unset; this runner is offline-only"
done

[[ -f $ROOT/frontend/dist/index.html ]] || fail 'frontend/dist is missing; build production assets first'
[[ -x $ROOT/frontend/node_modules/.bin/playwright ]] || fail 'frontend/node_modules is missing; run npm ci in frontend'

if [[ -x $ROOT/.tools/node/bin/node ]]; then
    export PATH="$ROOT/.tools/node/bin:$PATH"
fi

if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
    fail "127.0.0.1:$PORT is already listening"
fi

umask 077
mkdir -- "$OUT" || fail "output directory must not exist: $OUT"
mkdir -- "$OUT/state" "$OUT/test-results"
LOG="$OUT/terminal.log"
BASE="http://127.0.0.1:$PORT"

server=
runner=
runner_reaped=0
backend_failed=

# Each child leads a process group (set -m). Stop that group, then reap its
# leader. Forced shutdown or a non-TERM failure must not turn a run green.
stop() {
    local name=$1 pid=$2 reaped=$3 code=0 tick
    kill -TERM -- "-$pid" 2>/dev/null || true
    for (( tick = 0; tick < 40; tick++ )); do
        kill -0 -- "-$pid" 2>/dev/null || break
        sleep 0.25
    done
    if kill -KILL -- "-$pid" 2>/dev/null; then
        printf 'chromium.sh: %s ignored TERM for 10 s and was killed\n' "$name" >&2
        code=1
    fi
    if (( !reaped )); then
        local leader=0
        wait "$pid" 2>/dev/null || leader=$?
        if (( code == 0 && leader != 0 && leader != 143 )); then
            printf 'chromium.sh: %s exited with status %d\n' "$name" "$leader" >&2
            code=1
        fi
    fi
    return "$code"
}

cleanup() {
    local status=$?
    trap - EXIT
    trap '' INT TERM
    if [[ -n $runner ]]; then
        stop Playwright "$runner" "$runner_reaped" || (( status )) || status=1
    fi
    if [[ -n $server ]]; then
        kill -0 "$server" 2>/dev/null || backend_failed=${backend_failed:-'exited unexpectedly'}
        stop backend "$server" 0 || backend_failed=${backend_failed:-'teardown failed'}
    fi
    if [[ -n $backend_failed ]]; then
        tail -n 50 "$LOG" >&2 || true
        printf 'chromium.sh: backend %s; see %s\n' "$backend_failed" "$LOG" >&2
        (( status )) || status=1
    fi
    # A passing Playwright run alone does not qualify a shard.
    if (( status == 0 )); then
        mv -- "$OUT/playwright.json" "$OUT/report.json"
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

get() {
    curl --disable --fail --silent --noproxy 127.0.0.1 --max-time 2 "$BASE$1"
}

# Our own bind, then liveness, then the asynchronously loaded demo source.
ready() {
    grep -qF -- "Uvicorn running on $BASE" "$LOG" \
        && get /health/live \
            | "$PYTHON" -c 'import json, sys; sys.exit(json.load(sys.stdin).get("live") is not True)' \
        && get /api/v1/sources | "$PYTHON" -c '
import json, sys
catalog = json.load(sys.stdin)
sources = catalog["sources"]
sys.exit(any(s["mode"] == "live" for s in sources) or not any(
    s["id"] == catalog["preferred_source_id"] and s["mode"] == "demo"
    and s["status"] == "ready" and s["synthetic"] is True for s in sources))'
}

cd "$ROOT"
set -m
"$PYTHON" -m src.workstation.cli serve --host 127.0.0.1 --port "$PORT" --state-dir "$OUT/state" \
    >"$LOG" 2>&1 </dev/null &
server=$!
set +m

deadline=$(( SECONDS + 30 ))
until ready 2>/dev/null; do
    kill -0 "$server" 2>/dev/null || exit 1
    if (( SECONDS >= deadline )); then
        backend_failed='demo source not ready within 30 s'
        exit 1
    fi
    sleep 0.25
done

set -m
(
    cd "$ROOT/frontend"
    export CHROMIUM_REPORT="$OUT/playwright.json" PLAYWRIGHT_BASE_URL="$BASE"
    exec ./node_modules/.bin/playwright test \
        --shard="$SHARD" --forbid-only --retries=0 --workers=1 \
        --reporter=list,../tools/chromium-report.mjs --output="$OUT/test-results"
) </dev/null &
runner=$!
set +m

status=0
wait "$runner" || status=$?
runner_reaped=1
(( status == 0 )) || exit "$status"
[[ -s $OUT/playwright.json ]] || fail 'Playwright succeeded without a receipt'

# Let the last WebSocket disconnect finish. Never DELETE an owner here: a
# per-shard backend shutdown must not make a document leak disappear.
deadline=$(( SECONDS + 5 ))
while :; do
    remaining=$(get /api/v1/sessions | "$PYTHON" -c '
import json, sys
sessions = json.load(sys.stdin)["sessions"]
if not isinstance(sessions, list):
    sys.exit("invalid session registry")
print(len(sessions))')
    (( remaining )) || break
    (( SECONDS < deadline )) || fail "$remaining sessions still active after Chromium closed"
    sleep 0.25
done
printf 'chromium.sh: %s closed with zero active sessions\n' "$SHARD"
