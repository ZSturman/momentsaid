# Unattended model runs

Optional helpers written for the developer's Mac: they coordinate with LM Studio and with BetterWorkspace, a separate local tool. Nothing here is installed or turned on by default, and the app does not need it. `$DATA` below is the [data folder](OPERATIONS.md#data-folder).

## Detached extraction

Long runs are not tied to a terminal or a Claude session. A launchd job runs `ops/extraction-pipeline.zsh` under `caffeinate -ims` (no idle or system sleep while it runs).

| Item | Location |
|---|---|
| Job label | `local.conversation-archive.extraction` (user domain, `gui/$(id -u)`) |
| Job definition | `$DATA/launchd/local.conversation-archive.extraction.plist` (not in `~/Library/LaunchAgents`, so it does not start at login) |
| Current step and PID | `$DATA/extraction-pipeline.json` |
| Logs | `~/Library/Logs/BetterWorkspace/conversation-archive-extraction/pipeline-YYYYMMDD-HHMMSS.log` (one per start) and `launchd.log` |
| Reports written at the end | `docs/private/COVERAGE.md`; `extraction-status.json`, `eval-functional.json`, and `demo-report.json` in the data folder |

The steps, each of which skips completed work:

1. Check the LM Studio server; start it with `lms server start` if needed.
2. Extract in 3-hour segments. Before each segment, unload the model and load it fresh with 8 slots and 40,960 tokens, then run `extract-llm --workers 8 --hours 3`. Segments repeat until every recording is complete or a segment completes no new chunks.
3. `extract-llm --workers 1 --max-tokens 4096 --retry-tokens 12288` to retry failures.
4. `revalidate`: apply the latest validator to cached responses.
5. `reconcile`: model-judged conflicts and entities.
6. Write the reports.

If LM Studio is unreachable (16 consecutive connection failures), extraction stops with a non-zero exit and launchd starts the job again 10 minutes later. A successful run exits 0 and is not restarted.

**Why segments.** With these settings `llama-server` uses about 21 GB from the moment it loads. Over a long run, its in-RAM prompt cache (entries of 1.5–3 GB) and context checkpoints add to that. After about 20 hours the Mac was swapping, prompt processing fell to about 2.5 tokens/s and requests timed out; reloading the model restored the speed. The 3-hour reload keeps the server's memory near its starting size.

**Monitor**

```sh
cat "$DATA"/extraction-pipeline.json
tail -f ~/Library/Logs/BetterWorkspace/conversation-archive-extraction/pipeline-*.log
uv run conversation-archive extraction-status        # chunks, failures, rate over the last hour, estimated hours left
launchctl print gui/$(id -u)/local.conversation-archive.extraction | grep -E 'state|pid|last exit'
~/.lmstudio/bin/lms ps                # GENERATING while it works
sysctl vm.swapusage                   # swap nearly full plus few chunks in the last hour means memory thrashing
```

A stall shows up as `chunks_completed_last_hour` falling to single digits while `failed_chunks` rises. Recover with `bootout`, then `bootstrap`: the job reloads the model and retries the failed chunks.

**Stop, resume, recover**

```sh
launchctl bootout gui/$(id -u)/local.conversation-archive.extraction     # stop (in-flight chunks are lost and redone)
launchctl bootstrap gui/$(id -u) "$DATA"/launchd/local.conversation-archive.extraction.plist
```

Run the bootstrap again after a reboot or logout if the pipeline had not reached `complete`. Running the steps by hand from the project folder is equivalent. To remove the job after completion, run the `bootout` command; the plist file can stay. Failed chunks keep their error, recording, and line range in `extraction_chunk`, and `docs/private/COVERAGE.md` lists any that remain.

## Idle-time scheduler (themes pass)

The themes pass runs only while the Mac is otherwise unused. Two launch agents in `~/Library/LaunchAgents/` start at login and restart after a crash:

| Job | What it is |
|---|---|
| `local.conversation-archive.scheduler` | `conversation-archive scheduler run` (`src/conversation_archive/scheduler.py`): a small Python loop, about 0.1 s of CPU per poll; it never keeps a model loaded to watch |
| `local.conversation-archive.agent` | the menu-bar helper (`ops/agent/ConversationArchiveAgent.swift`, built by `ops/agent/build.sh` into the data folder's `agent/`): status, controls and the countdown panel |

Logs: `~/Library/Logs/BetterWorkspace/conversation-archive-scheduler/` (`scheduler.log`, `worker.log`, `launchd.log`, `agent.log`). State and settings: `scheduler-state.json`, `scheduler.json`; commands arrive as files in `scheduler-commands/`.

**When it starts.** No keyboard, mouse or trackpad input for `idle_minutes` (default 10, from CoreGraphics' HID idle time), then every check must pass continuously for `clear_seconds` (60):
- macOS memory pressure normal (`kern.memorystatus_vm_pressure_level`), at least 45% of memory free, swap not grown more than 512 MB in two minutes;
- on AC power (`require_ac_power`);
- no app holding the display awake (video, presentations, screen sharing);
- Claude Code quiet: no `~/.claude/sessions/<pid>.json` of a live process with `status: busy`, and no shell running under a `claude` process (tool commands and background builds);
- Codex quiet: no rollout log in `~/.codex/sessions/` written in the last 30 minutes whose last turn event is `task_started`, and no shell running under a `codex` process;
- no build or test tool (xcodebuild, swift, cargo, pytest, npm, …) using CPU, and other processes together using less than 1.5 cores;
- no other model loaded in LM Studio and no other app's hold or lease.
If processes cannot be listed, that counts as busy.

**Countdown.** The helper shows a floating, non-activating panel (it cannot become the key window and is not shown over full-screen apps) with Start Now, Not Yet (15 min, 30 min, 1 h, 2 h, custom) and Don't Start This Session. The same buttons are on the Add & process page. Without the helper, a notification banner (no buttons) is posted instead. Any input cancels the countdown; at the end every check is repeated.

**Starting.** The scheduler places a hold in `~/Library/Application Support/LocalModelLeases/` and waits (up to 4 minutes) for BetterWorkspace's AgentMonitor to acknowledge that it has queued its model work and released any model it loaded; with no acknowledgement it backs off for 30 minutes. It unloads stray copies of its own instance, loads Gemma as `conversation-archive-themes` (2 slots, 16,384 context) while checking memory pressure every half second and input every second, writes a lease for that instance, and starts `conversation-archive themes-llm --guard --served-as conversation-archive-themes` under `caffeinate -i -w`.

**Stopping.** Input in two of three one-second polls (a single bump of the mouse is ignored), memory pressure (checked every 2 s), another model or a display-awake app (every 10 s), a busy agent (every 15 s), sleep, or Pause: the worker is sent SIGTERM and stops submitting; the instance is unloaded through LM Studio's API immediately, so requests in flight end at once and their chunks are left unrecorded (redone next run); the worker exits within its 3-second grace or is killed after 8 seconds (each chunk is one SQLite transaction); the lease and hold are removed and AgentMonitor resumes. The page shows how long the last stop took.

**Start Now (manual run).** From the menu-bar icon, the countdown panel, the Add & process page or `conversation-archive scheduler start-now`. It skips the idle, CPU, agent, display-awake and power checks, clears Not Yet / Don't Start / cooldown / stopped, places the hold at once and shows *getting ready* (`preparing`) while BetterWorkspace's AgentMonitor finishes its current request and acknowledges. If something only you can fix is in the way (another app's unleased model in LM Studio, less than `min_free_percent_to_start` free memory, critical pressure, another app's hold or lease), the phase becomes `needs_you`: one notification, plus a floating panel and menu items listing *Eject <model>* (unloads that instance through LM Studio's API, only when you click it, never one another app has leased) and *Quit <app>* (an ordinary Quit, so apps ask about unsaved work) for the apps using the most memory (helpers counted toward their app, Safari's web pages toward Safari; BetterWorkspace is left out because the hold already pauses it). It starts by itself as soon as there is room, and gives up after `manual_wait_minutes` (30) with a notification. Cancel Start or Pause releases the hold.

A manual run ignores keyboard and mouse input, busy agents and display-awake apps, runs 3-hour segments back to back until Pause or completion, and runs the worker with `--tolerate-warning` (it yields only at *critical* pressure or under 8% free). At critical pressure the model is unloaded and the run goes back to `preparing` with the hold kept, then resumes by itself; three such pauses in a row end it. Pressing Start Now during an idle run turns it into a manual run. While running, the menu-bar title shows the percentage read and the menu shows a progress bar, recordings read in this run, the rate per hour and the time left (`progress` in `scheduler-state.json`, refreshed every 15 s).

**Hysteresis.** A pause for memory pressure starts a 60-minute cooldown; three in a row stop automatic runs until Resume. A failed start backs off 30 minutes. "Not yet" and "Don't start this session" survive restarts; the latter ends when the Mac wakes from sleep, at the next login, or after 12 hours.

**Ownership.** The private instance name means requests can never make LM Studio load Gemma on demand, and the scheduler unloads only `conversation-archive-themes` (or `conversation-archive-themes:N`). BetterWorkspace's AgentMonitor skips instances leased by another app and honors holds. Unknown apps' models are never unloaded automatically: they make the scheduler wait, and during Start Now you are offered an Eject button for any that no other app has leased.

```sh
uv run conversation-archive scheduler status
uv run conversation-archive scheduler pause | resume | start-now | enable | disable | skip-session
uv run conversation-archive scheduler not-yet --minutes 90
uv run conversation-archive scheduler set --idle-minutes 15 --countdown-minutes 3
launchctl bootout gui/$(id -u)/local.conversation-archive.scheduler      # remove until next login
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.conversation-archive.scheduler.plist
```

With Gemma 4 12B loaded and ordinary apps open, free memory falls from about 77% to 20%, and memory pressure can reach *warning* within a minute; the scheduler then pauses, so runs happen mainly when other apps are idle or closed.

**Setup.** The scheduler is optional and written for one particular Mac. Nothing installs its launch agents, and the explorer hides its panel when it has never run. To keep it off, use `launchctl disable gui/$(id -u)/local.conversation-archive.scheduler` and the same for `local.conversation-archive.agent`.
