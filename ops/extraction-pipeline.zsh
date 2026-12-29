#!/bin/zsh
# Resumable extraction pipeline, run detached by launchd (see docs/IDLE_SCHEDULER.md).
# Steps: extract remaining recordings, retry failures with a larger output limit, apply the latest
# validator to cached responses, reconcile, and write reports. Every step skips completed work, so
# rerunning after a crash, reboot, or LM Studio outage resumes where it stopped.
set -u
PROJECT="${0:A:h:h}"
DATA="$HOME/Library/Application Support/Conversation Archive"
FORMER="$HOME/Library/Application Support/Marco Polo Life Archive"  # the app's former name
[[ ! -e "$DATA/archive.sqlite" && -e "$FORMER/archive.sqlite" ]] && DATA="$FORMER"
LOGDIR="$HOME/Library/Logs/BetterWorkspace/conversation-archive-extraction"
LMS="$HOME/.lmstudio/bin/lms"
MODEL="google/gemma-4-12b-qat"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/pipeline-$(date +%Y%m%d-%H%M%S).log"
exec >> "$LOG" 2>&1
STATE="$DATA/extraction-pipeline.json"

step() {
  print -r -- "$(date '+%F %T') [pid $$] $1"
  printf '{"pid": %d, "step": "%s", "updated": "%s", "log": "%s"}\n' $$ "$1" "$(date -u +%FT%TZ)" "$LOG" > "$STATE"
}

cd "$PROJECT" || exit 1
step starting
if ! curl -s --max-time 5 http://127.0.0.1:1234/v1/models >/dev/null; then
  step starting-lmstudio-server
  "$LMS" server start || true
  sleep 30
fi
if ! curl -s --max-time 5 http://127.0.0.1:1234/v1/models >/dev/null; then
  step lmstudio-unreachable-will-retry
  exit 75
fi
# Prints "<recordings not yet complete> <complete chunks>" for the model revision.
progress() {
  uv run conversation-archive extraction-status | "$PROJECT/.venv/bin/python" -c \
    'import json,sys; s=json.load(sys.stdin); print(sum(t["recordings"]-t["complete"] for t in s["threads"]), s["chunks"]-s["failed_chunks"])'
}
# llama-server keeps a prompt cache and context checkpoints in RAM that grow over a long run. On a
# 24 GB Mac that pushed the system into swap after about 20 hours of server uptime, and prompt
# processing fell to 2.5 tokens/s. Extract in 3-hour segments, reloading the model before each so its
# memory starts fresh. Eight parallel requests need a 40,960-token shared context.
while true; do
  read pending done_before <<< "$(progress)"
  [[ $pending == 0 ]] && break
  step loading-model
  "$LMS" unload "$MODEL" >/dev/null 2>&1
  "$LMS" load "$MODEL" --parallel 8 -c 40960 --ttl 7200 -y || { step model-load-failed-will-retry; exit 75; }
  step extracting
  uv run conversation-archive extract-llm --workers 8 --hours 3 || { step extraction-interrupted-will-retry; exit 75; }
  read pending done_after <<< "$(progress)"
  # A segment that completes nothing new leaves only persistent failures for the retry step.
  [[ $done_after == $done_before ]] && break
done
step retrying-failures
uv run conversation-archive extract-llm --workers 1 --max-tokens 4096 --retry-tokens 12288 || { step retry-interrupted-will-retry; exit 75; }
step revalidating
uv run conversation-archive revalidate || { step revalidate-failed; exit 1; }
step reconciling
uv run conversation-archive reconcile || { step reconcile-failed; exit 1; }
step reporting
uv run conversation-archive coverage-report --output "$PROJECT/docs/private/COVERAGE.md"
uv run conversation-archive extraction-status > "$DATA/extraction-status.json"
uv run conversation-archive evaluate "$DATA/eval-cases.json" > "$DATA/eval-functional.json"
uv run conversation-archive demo --output "$DATA/demo-report.json" > /dev/null
chmod 600 "$DATA"/*.json
step complete
