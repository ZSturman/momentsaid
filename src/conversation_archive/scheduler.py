"""Idle-aware scheduler for the themes pass.

A lightweight launchd agent (`conversation-archive scheduler run`) watches the Mac and runs the existing `conversation-archive themes-llm` worker
only while nobody needs the computer:

watching   no keyboard/mouse input for `idle_minutes`, then every safety check must pass for a minute:
           macOS memory pressure normal, enough free memory, swap not growing, on AC power, no video playing,
           Codex, Claude Code and builds quiet, no other LM Studio model loaded, no other app's hold or lease.
countdown  a non-activating panel (menu-bar helper) offers Start now / Not yet / Don't start this session for
           `countdown_minutes`; with no answer the job starts if every check still passes. Input cancels it.
starting   place a hold (BetterWorkspace's AgentMonitor queues its model work and releases its own model, and
           acknowledges), load Gemma under a private identifier while watching memory pressure every half
           second, lease the instance, start the worker.
running    input in two of three one-second polls, memory pressure, another model, a busy agent, sleep, or a
           Pause command stops it: the worker stops submitting and keeps completed chunks; the model is unloaded
           through LM Studio's API; the hold and lease are released, so BetterWorkspace resumes.

Start Now is a manual run: it skips the idle, CPU, agent, display and power checks, places the hold at once and
waits ("preparing") for BetterWorkspace to step back. If another app's model or too little free memory is in the
way it asks the person ("needs_you": which models to eject, which apps to close) and starts by itself once they
are gone. A manual run ignores keyboard and mouse input, tolerates "warning" memory pressure, runs segment after
segment until Pause or completion, and after a critical-pressure pause goes back to waiting instead of giving up.

Pauses for memory pressure start a cooldown (hysteresis); repeated ones stop automatic runs until Resume. State,
postponements and suppression survive restarts in scheduler-state.json. Gemma is never loaded just to watch.
"""
from collections import deque
from hashlib import sha256
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time

from . import leases
from .db import DATA

OWNER = "conversation-archive"
INSTANCE = "conversation-archive-themes"
MODEL = "google/gemma-4-12b-qat"
LMS = Path.home() / ".lmstudio/bin/lms"
LM_BASE = "http://127.0.0.1:1234"
MONITOR_STATUS = Path.home() / "Library/Application Support/LocalAIAgentCompletionMonitor/status.json"
MONITOR_OWNER = "better-workspace-agent-monitor"
LOG_DIR = Path.home() / "Library/Logs/BetterWorkspace/conversation-archive-scheduler"

DEFAULTS = {
    "enabled": True,
    "idle_minutes": 10,               # no keyboard or mouse input for this long before anything is considered
    "countdown_minutes": 5,
    "require_ac_power": True,
    "min_free_percent_to_start": 45,  # kern.memorystatus_level
    "swap_growth_mb": 512,            # swap growing this much within 2 minutes blocks a start
    "cpu_busy_cores": 1.5,            # other processes using more than this many cores means work is running
    "clear_seconds": 60,              # checks must pass continuously this long before a countdown (hysteresis)
    "pressure_cooldown_minutes": 60,
    "max_pressure_pauses": 3,         # then automatic runs stop until Resume
    "start_failure_cooldown_minutes": 30,
    "suppress_hours": 12,             # "Don't start this session" lasts until wake, login, or this many hours
    "monitor_ack_seconds": 240,       # how long BetterWorkspace may take to finish a request and step back
    "manual_wait_minutes": 30,        # Start Now gives up if it still cannot start after this long
    "workers": 2,
    "context": 16384,
    "segment_hours": 3,
    "dry_run": False,                 # tests: no model load, a harmless stand-in worker
}
BUILD_TOOLS = {"xcodebuild", "swift-build", "swift-frontend", "swift-test", "clang", "ld", "cargo", "rustc", "go",
               "gradle", "java", "make", "cmake", "ninja", "pytest", "jest", "vitest", "tsc", "webpack", "esbuild",
               "npm", "pnpm", "yarn", "bun", "ibtool", "actool", "simctl"}
SHELLS = {"zsh", "bash", "sh", "fish", "dash"}
IGNORED_CPU = re.compile(r"llama-server|LM Studio|conversation_archive|conversation-archive scheduler|themes-llm|WindowServer|kernel_task|marco_archive|"
                         r"ConversationArchiveAgent|MarcoArchiveAgent")  # marco_archive, MarcoArchiveAgent: former names


def now_iso(at=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(at or time.time()))


# ------------------------------------------------------------------------------------------------ the Mac

class Mac:
    """Read-only probes of the machine. Every method fails conservatively."""

    def __init__(self):
        self._swap = deque(maxlen=40)

    def idle_seconds(self):
        """Seconds since the last keyboard, mouse or trackpad event (CoreGraphics, HID system state)."""
        try:
            import ctypes
            graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            graphics.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
            graphics.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
            return float(graphics.CGEventSourceSecondsSinceLastEventType(1, 0xFFFFFFFF))
        except (OSError, AttributeError):
            pass
        try:
            out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True,
                                 timeout=5).stdout
            return int(re.search(r'"HIDIdleTime" = (\d+)', out)[1]) / 1e9
        except (OSError, TypeError, subprocess.SubprocessError):
            return 0.0  # Unknown means "the person may be here".

    @staticmethod
    def _sysctl(name):
        try:
            return int(subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True,
                                      timeout=5).stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def pressure(self):
        """1 normal, 2 warning, 4 critical (the Activity Monitor memory-pressure state)."""
        return self._sysctl("kern.memorystatus_vm_pressure_level") or 4

    def free_percent(self):
        value = self._sysctl("kern.memorystatus_level")
        return 0 if value is None else value

    def swap_growth_mb(self):
        """Swap growth over the last two minutes of samples."""
        try:
            out = subprocess.run(["/usr/sbin/sysctl", "-n", "vm.swapusage"], capture_output=True, text=True,
                                 timeout=5).stdout
            used = float(re.search(r"used = ([\d.]+)M", out)[1])
        except (OSError, TypeError, ValueError, subprocess.SubprocessError):
            return 0.0
        now = time.monotonic()
        self._swap.append((now, used))
        recent = [u for t, u in self._swap if now - t <= 120]
        return max(0.0, used - min(recent)) if recent else 0.0

    def on_ac_power(self):
        try:
            return "AC Power" in subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True,
                                                timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return False

    def display_kept_awake(self):
        """Apps holding the display awake (video, presentations, screen sharing): someone may be watching."""
        try:
            out = subprocess.run(["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True,
                                 timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return ["power assertions unavailable"]
        owners = re.findall(r"pid \d+\(([^)]+)\):[^\n]*\b(?:PreventUserIdleDisplaySleep|NoDisplaySleepAssertion)\b",
                            out)
        return sorted(set(owners))

    def processes(self):
        """(pid, ppid, cpu, command) for every process, or None if `ps` fails. Cached for two seconds."""
        cached = getattr(self, "_rows", None)
        if cached and time.monotonic() - cached[0] < 2:
            return cached[1]
        rows = self._list_processes()
        self._rows = (time.monotonic(), rows)
        return rows

    @staticmethod
    def _list_processes():
        try:
            out = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,pcpu=,command="], capture_output=True, text=True,
                                 timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        rows = []
        for line in out.splitlines():
            parts = line.split(None, 3)
            if len(parts) == 4:
                try:
                    rows.append((int(parts[0]), int(parts[1]), float(parts[2]), parts[3]))
                except ValueError:
                    continue
        return rows or None

    def agents(self):
        return agent_activity(self.processes(), Path.home(), time.time())

    def cores(self):
        return other_cpu_cores(self.processes())

    @staticmethod
    def lm_instances():
        """Loaded LM Studio instance ids, or None when the server is unreachable."""
        try:
            opener = build_opener(ProxyHandler({}))
            with opener.open(LM_BASE + "/api/v1/models", timeout=5) as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        return [instance.get("id") for model in data.get("models", []) for instance in model.get("loaded_instances", [])]

    @staticmethod
    def lm_sizes():
        """{instance id: model size in bytes} for loaded LM Studio instances."""
        try:
            with build_opener(ProxyHandler({})).open(LM_BASE + "/api/v1/models", timeout=5) as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return {instance.get("id"): model.get("size_bytes") or 0 for model in data.get("models", [])
                for instance in model.get("loaded_instances", [])}

    @staticmethod
    def memory_apps():
        try:
            out = subprocess.run(["/bin/ps", "-axo", "rss=,command="], capture_output=True, text=True,
                                 timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        rows = []
        for line in out.splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                rows.append((int(parts[0]), parts[1]))
        return app_memory(rows)

    @staticmethod
    def monitor_running():
        """BetterWorkspace's AgentMonitor heartbeat is recent."""
        try:
            status = json.loads(MONITOR_STATUS.read_text())
            return time.time() - float(status.get("heartbeat", 0)) < 120 and status.get("phase") != "stopped"
        except (OSError, ValueError, TypeError):
            return False


def agent_activity(rows, home, now, quiet_seconds=1800):
    """Reasons Codex, Claude Code or a build is working; empty when everything is quiet.

    Signals, in order of reliability:
    - Claude Code session files (~/.claude/sessions/<pid>.json) report status "busy" while a turn runs;
    - Codex rollout logs end with `task_started` while a task runs (`task_complete` / `turn_aborted` after);
    - a shell running under a `claude` or `codex` process is a tool command, including background builds;
    - build and test tools using CPU anywhere;
    - other processes using more than `cpu_busy_cores` (checked by the caller).
    An open but idle session has none of these. If processes cannot be listed, that itself is a reason."""
    reasons = []
    if rows is None:
        return ["could not list processes"]
    alive = {pid for pid, *_ in rows}
    for path in (home / ".claude/sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if data.get("pid") in alive and data.get("status") == "busy":
            reasons.append(f"Claude Code is working ({data.get('name') or Path(str(data.get('cwd', ''))).name})")
    for path in (home / ".codex/sessions").glob("*/*/*/rollout-*.jsonl"):
        try:
            stat = path.stat()
            if now - stat.st_mtime > quiet_seconds:
                continue
            with path.open("rb") as handle:
                handle.seek(max(0, stat.st_size - 65536))
                tail = handle.read().decode("utf-8", "replace")
        except OSError:
            continue
        events = re.findall(r'"type":"(task_started|task_complete|turn_aborted)"', tail)
        if events and events[-1] == "task_started":
            reasons.append(f"Codex is working ({path.stem[8:27]})")
    children = {}
    for pid, ppid, cpu, command in rows:
        children.setdefault(ppid, []).append((pid, cpu, command))

    def name(command):
        return Path(command.split()[0]).name if command.split() else ""

    roots = [(pid, "Claude Code" if name(command) == "claude" or "/claude-code/" in command else "Codex")
             for pid, _, _, command in rows
             if name(command) == "claude" or "/claude-code/" in command or name(command) == "codex"]
    seen = set()
    for root, agent in roots:
        stack = list(children.get(root, []))
        while stack:
            pid, cpu, command = stack.pop()
            if pid in seen:
                continue
            seen.add(pid)
            args = command.split()
            if name(command) in SHELLS and ("-c" in args[1:3] or "-lc" in args[1:3]):
                reasons.append(f"{agent} is running a command")
                break
            stack.extend(children.get(pid, []))
    for pid, ppid, cpu, command in rows:
        if name(command) in BUILD_TOOLS and cpu >= 2:
            reasons.append(f"{name(command)} is running")
    return sorted(set(reasons))


# BetterWorkspace is paused through the hold instead of being closed.
NOT_CLOSABLE = {"ConversationArchiveAgent", "MarcoArchiveAgent", "LM Studio", "BetterWorkspace", "Finder", "Dock", "SystemUIServer",
                "Control Center", "NotificationCenter", "Spotlight", "loginwindow", "WindowManager"}


def app_memory(rows, limit=5, min_mb=250):
    """The apps using the most memory, as [{"name", "mb"}], from (rss KB, command) rows. Helper processes count
    toward the outermost .app bundle (Codex's helpers toward ChatGPT); web pages count toward Safari. The model
    server and system processes are left out: they are not something the person can close."""
    totals = {}
    for rss, command in rows:
        path = command.split(" -", 1)[0]
        if "WebKit.framework" in path and "WebContent" in path:
            name = "Safari"
        elif ".app/" in path and not path.startswith(("/System/Library/", "/usr/", "/Library/Apple/")):
            name = Path(path.split(".app/", 1)[0]).name
        else:
            continue
        if name in NOT_CLOSABLE:
            continue
        totals[name] = totals.get(name, 0) + rss / 1024
    ranked = sorted(totals.items(), key=lambda item: -item[1])
    return [{"name": name, "mb": round(mb)} for name, mb in ranked if mb >= min_mb][:limit]


def other_cpu_cores(rows):
    if rows is None:
        return 99.0
    return sum(cpu for _, _, cpu, command in rows if not IGNORED_CPU.search(command)) / 100.0


# ------------------------------------------------------------------------------------------ the worker

class Controller:
    """Loads and unloads the private model instance and runs the existing `conversation-archive themes-llm` worker."""

    def __init__(self, db_path, config, log):
        self.db_path, self.config, self.log = Path(db_path), config, log
        self.worker = None
        self.awake = None
        self.loader = None
        self.tolerate_warning = False

    # model
    def start_server(self):
        subprocess.run([str(LMS), "server", "start"], capture_output=True, timeout=60)

    def unload_own(self):
        """Unload every instance this job owns (its private identifier, or a stray copy of it)."""
        if self.config["dry_run"]:
            return []
        ids = [i for i in (Mac.lm_instances() or []) if i == INSTANCE or str(i).startswith(INSTANCE + ":")]
        for instance in ids:
            self.unload_instance(instance)
        return ids

    def unload_instance(self, instance):
        if self.config["dry_run"]:
            return
        try:
            request = Request(LM_BASE + "/api/v1/models/unload", data=json.dumps({"instance_id": instance}).encode(),
                              headers={"Content-Type": "application/json"})
            build_opener(ProxyHandler({})).open(request, timeout=20).read()
        except OSError:
            subprocess.run([str(LMS), "unload", instance], capture_output=True, timeout=30)

    def begin_load(self):
        if self.config["dry_run"]:
            self.loader = subprocess.Popen(["/bin/sleep", "1"])
        else:
            self.loader = subprocess.Popen([str(LMS), "load", MODEL, "--identifier", INSTANCE, "--parallel",
                                            str(self.config["workers"]), "-c", str(self.config["context"]),
                                            "--ttl", "1800", "-y"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def load_finished(self):
        """None while loading, True when loaded, False on failure."""
        code = self.loader.poll()
        if code is None:
            return None
        if self.config["dry_run"]:
            return code == 0
        return code == 0 and INSTANCE in (Mac.lm_instances() or [])

    def cancel_load(self):
        if self.loader and self.loader.poll() is None:
            self.loader.terminate()
        self.unload_own()

    # worker
    def start_worker(self):
        if self.config["dry_run"]:
            command = ["/bin/sleep", str(int(self.config["segment_hours"] * 3600))]
        else:
            command = [sys.executable, "-m", "conversation_archive.cli", "--db", str(self.db_path), "themes-llm",
                       "--workers", str(self.config["workers"]), "--hours", str(self.config["segment_hours"]),
                       "--guard", "--served-as", INSTANCE] + (["--tolerate-warning"] if self.tolerate_warning else [])
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        output = (LOG_DIR / "worker.log").open("a")
        self.worker = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                       cwd=str(self.db_path.parent), start_new_session=True)
        # Hold an idle-sleep assertion only while the worker runs; it ends with the worker.
        self.awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(self.worker.pid)])
        return self.worker.pid

    def worker_exit(self):
        return None if not self.worker else self.worker.poll()

    def signal_worker(self):
        """SIGTERM: the worker stops submitting at once and exits 75 within a few seconds."""
        if self.worker and self.worker.poll() is None:
            self.worker.send_signal(signal.SIGTERM)

    def stop_worker(self, timeout=8.0):
        """Wait for the signalled worker; SIGKILL it if it has not exited by `timeout`."""
        if not self.worker or self.worker.poll() is not None:
            return "not running"
        self.worker.send_signal(signal.SIGTERM)
        try:
            self.worker.wait(timeout)
            return "stopped"
        except subprocess.TimeoutExpired:
            self.worker.kill()  # Safe: each chunk is written in one SQLite transaction.
            self.worker.wait(5)
            return "killed"

    def adopt_orphans(self):
        """After a scheduler crash: stop a worker it started earlier and unload its model."""
        rows = Mac._list_processes() or []
        stopped = []
        for pid, _, _, command in rows:
            if "themes-llm" in command and f"--served-as {INSTANCE}" in command and pid != os.getpid():
                try:
                    os.kill(pid, signal.SIGTERM)
                    stopped.append(pid)
                except OSError:
                    pass
        deadline = time.time() + 8
        while stopped and time.time() < deadline and any(_alive(p) for p in stopped):
            time.sleep(0.25)
        for pid in stopped:
            if _alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        return stopped

    def regroup(self):
        if self.config["dry_run"]:
            return
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / "group-themes.log").open("w") as log:  # Latest run only, so a failure can be found.
            subprocess.Popen([sys.executable, "-m", "conversation_archive.cli", "--db", str(self.db_path), "group-themes"],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def remaining(self):
        """(recordings left, recordings) for the themes revision; read-only."""
        import sqlite3
        try:
            db = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=10)
            revision = db.execute("SELECT value FROM settings WHERE key='themes_revision'").fetchone()
            total = db.execute("SELECT count(*) FROM recording WHERE present=1 AND active_version IS NOT NULL").fetchone()[0]
            done = db.execute("""SELECT count(*) FROM recording r JOIN stage s ON s.recording_id=r.id AND s.name='themes'
                AND s.revision=? AND s.input_key=r.active_version AND s.status='complete' WHERE r.present=1""",
                              (revision[0] if revision else "",)).fetchone()[0]
            db.close()
            return total - done, total
        except Exception:
            return None, None


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ----------------------------------------------------------------------------------------- the scheduler

class Scheduler:
    def __init__(self, mac, controller, *, data=DATA, clock=time.time, monotonic=time.monotonic, sleep=time.sleep,
                 lease_root=leases.ROOT, notify=None, log=None):
        self.mac, self.controller = mac, controller
        self.data = Path(data)
        self.clock, self.monotonic, self.sleep = clock, monotonic, sleep
        self.lease_root = lease_root
        self.notify = notify or post_notification
        self.log = log or (lambda text: None)
        self.config_path = self.data / "scheduler.json"
        self.state_path = self.data / "scheduler-state.json"
        self.commands = self.data / "scheduler-commands"
        self.config = self.load_config()
        controller.config = self.config
        self.state = self.load_state()
        self.inputs = deque(maxlen=3)
        self.last_poll = None
        self.last_wall, self.last_mono = self.clock(), self.monotonic()
        self.checks = {}
        self.cache = {}

    # persistence
    def load_config(self):
        try:
            stored = json.loads(self.config_path.read_text())
        except (OSError, ValueError):
            stored = {}
        return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}

    def save_config(self):
        _atomic(self.config_path, {k: self.config[k] for k in DEFAULTS})

    def load_state(self):
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            state = {}
        state.setdefault("phase", "watching")
        state.setdefault("history", [])
        return state

    def save(self):
        self.state["updated"] = self.clock()
        self.state["config"] = self.config
        _atomic(self.state_path, self.state)

    def set_phase(self, phase, reason=""):
        if (self.state.get("phase"), self.state.get("reason")) != (phase, reason):
            self.log(f"{phase}: {reason}" if reason else phase)
            self.state["phase_since"] = self.clock()
        self.state["phase"], self.state["reason"] = phase, reason

    def event(self, kind, **detail):
        entry = {"at": self.clock(), "event": kind, **detail}
        self.state["history"] = ([entry] + self.state.get("history", []))[:40]
        self.log(f"{kind} {json.dumps(detail)}" if detail else kind)

    # commands from the explorer or the menu-bar helper
    def read_commands(self):
        commands = []
        if self.commands.is_dir():
            for path in sorted(self.commands.glob("*.json")):
                try:
                    commands.append(json.loads(path.read_text()))
                except (OSError, ValueError):
                    pass
                path.unlink(missing_ok=True)
        return commands

    def apply(self, command):
        action = command.get("action")
        now = self.clock()
        prompt = self.state.get("prompt") or {}
        if action in {"not_yet", "skip_session"} and command.get("prompt") and command["prompt"] != prompt.get("id"):
            return  # An answer to a countdown that is already gone.
        if action == "enable":
            self.config["enabled"] = True
        elif action == "disable":
            self.config["enabled"] = False
        elif action == "set":
            for key in ("idle_minutes", "countdown_minutes"):
                if key in command:
                    self.config[key] = max(1, min(240, float(command[key])))
            for key in ("require_ac_power",):
                if key in command:
                    self.config[key] = bool(command[key])
        elif action == "start_now":
            self.state["start_now"] = True
            for key in ("postponed_until", "suppressed_until", "cooldown_until", "stopped", "manual_pause"):
                self.state.pop(key, None)
            self.state["pressure_pauses"] = 0
        elif action == "cancel":
            self.state["cancel_start"] = True
        elif action == "unload_foreign":
            self.state["unload_foreign"] = [str(i) for i in command.get("instances") or []]
        elif action == "not_yet":
            minutes = max(1, min(24 * 60, float(command.get("minutes", 30))))
            self.state["postponed_until"] = now + minutes * 60
            self.state.pop("prompt", None)
            self.event("postponed", minutes=minutes)
        elif action == "skip_session":
            self.state["suppressed_until"] = now + self.config["suppress_hours"] * 3600
            self.state.pop("prompt", None)
            self.event("suppressed_for_session")
        elif action == "pause":
            self.state["manual_pause"] = True
        elif action == "resume":
            for key in ("manual_pause", "postponed_until", "suppressed_until", "cooldown_until", "stopped"):
                self.state.pop(key, None)
            self.state["pressure_pauses"] = 0
        self.save_config()

    # input
    def poll_input(self):
        """Record whether keyboard or mouse input happened since the previous poll."""
        now = self.monotonic()
        idle = self.mac.idle_seconds()
        elapsed = (now - self.last_poll) if self.last_poll is not None else None
        # New input since the previous poll; the first poll counts only input within the last second.
        fresh = idle < (elapsed - 0.25 if elapsed is not None else 1.0)
        self.inputs.append(fresh)
        self.last_poll = now
        self.state["idle_seconds"] = round(idle)
        return idle

    def person_returned(self):
        """Input in two of the last three polls (a second apart). A single bump of the mouse is not a return."""
        return sum(self.inputs) >= 2

    # safety
    def blockers(self, *, for_start=True):
        reasons = []
        if self.config["require_ac_power"] and not self.mac.on_ac_power():
            reasons.append("on battery power")
        pressure = self.mac.pressure()
        if pressure >= 2:
            reasons.append("macOS memory pressure is " + ("critical" if pressure >= 4 else "elevated"))
        free = self.mac.free_percent()
        if for_start and free < self.config["min_free_percent_to_start"]:
            reasons.append(f"only {free}% of memory free (needs {self.config['min_free_percent_to_start']}%)")
        growth = self.mac.swap_growth_mb()
        if growth > self.config["swap_growth_mb"]:
            reasons.append(f"swap grew {growth:.0f} MB in two minutes")
        watching = self.mac.display_kept_awake()
        if watching:
            reasons.append("an app is keeping the display awake (" + ", ".join(watching) + ")")
        reasons.extend(self.mac.agents())
        cores = self.mac.cores()
        if cores > self.config["cpu_busy_cores"]:
            reasons.append(f"other work is using {cores:.1f} CPU cores")
        instances = self.mac.lm_instances()
        foreign = [i for i in (instances or []) if i != INSTANCE and not str(i).startswith(INSTANCE + ":")]
        if foreign:
            reasons.append("LM Studio has another model loaded (" + ", ".join(foreign) + ")")
        for item in leases.active("holds", self.lease_root, exclude=OWNER, now=self.clock()):
            reasons.append(f"{item.get('owner')} has asked apps to leave the Mac alone")
        for item in leases.active("leases", self.lease_root, exclude=OWNER, now=self.clock()):
            reasons.append(f"{item.get('owner')} is using a model")
        self.state["last_check"] = {"at": self.clock(), "pressure": pressure, "free_percent": free,
                                    "swap_growth_mb": round(growth), "cpu_cores": round(cores, 2),
                                    "lm_instances": instances, "reasons": reasons}
        return reasons

    # the loop
    def tick(self):
        now = self.clock()
        wall, mono = now, self.monotonic()
        slept = (wall - self.last_wall) - (mono - self.last_mono) > 30
        self.last_wall, self.last_mono = wall, mono
        self.state["heartbeat"] = now
        self.state["pid"] = os.getpid()
        for command in self.read_commands():
            self.apply(command)
        if slept:
            self.event("woke_from_sleep")
            self.state.pop("suppressed_until", None)  # A new session.
            self.state.pop("prompt", None)
            self.state.pop("start_now", None)
            self.inputs.clear()
            self.state.pop("clear_since", None)  # Checks must pass again after waking.
            if self.state["phase"] in {"running", "starting"}:
                self.pause("the Mac slept", cooldown=0)
            elif self.state["phase"] in PREPARING:
                self.end_manual_wait("The Mac slept before processing could start")
            else:
                self.set_phase("watching", "The Mac woke from sleep")
            return self.save()
        phase = self.state["phase"]
        if self.state.pop("start_now", False):
            if phase in {"running", "starting"}:
                if not self.state.get("manual"):
                    self.state["manual"] = True  # You are here and want it running: input no longer stops it.
                    self.event("run_kept_by_you")
            elif phase not in PREPARING:
                self.begin_manual()
                return self.save()
        if phase in {"running", "starting"}:
            self.tick_running()
        elif phase in PREPARING:
            self.tick_preparing()
        elif phase == "countdown":
            self.tick_countdown()
        else:
            self.tick_watching()
        self.save()

    def tick_watching(self):
        now = self.clock()
        idle = self.poll_input()
        left, total = self.controller.remaining()
        self.state["remaining"], self.state["total"] = left, total
        if not self.config["enabled"]:
            return self.set_phase("disabled", "Automatic processing is turned off")
        if self.state.get("stopped"):
            return self.set_phase("stopped", self.state["stopped"] + ". Press Resume to allow automatic runs again.")
        if left == 0:
            return self.set_phase("complete", "Every recording has been read")
        if self.state.get("manual_pause"):
            return self.set_phase("paused", "Paused by you. Press Resume to allow automatic runs.")
        if (self.state.get("postponed_until") or 0) > now:
            return self.set_phase("postponed", "Postponed until " + time.strftime(
                "%H:%M", time.localtime(self.state["postponed_until"])))
        if (self.state.get("suppressed_until") or 0) > now:
            return self.set_phase("suppressed", "Not starting this session (until the Mac wakes, you log in "
                                                "again, or " + time.strftime("%H:%M", time.localtime(
                                                    self.state["suppressed_until"])) + ")")
        if (self.state.get("cooldown_until") or 0) > now:
            return self.set_phase("cooldown", self.state.get("cooldown_reason", "Cooling down") + "; trying again "
                                  "after " + time.strftime("%H:%M", time.localtime(self.state["cooldown_until"])))
        if idle < self.config["idle_minutes"] * 60:
            self.state.pop("clear_since", None)
            return self.set_phase("watching", f"Waiting for {self.config['idle_minutes']:g} minutes without "
                                              f"keyboard or mouse input")
        if now - self.checks.get("safety", 0) < 30:
            return
        self.checks["safety"] = now
        reasons = self.blockers()
        if reasons:
            self.state.pop("clear_since", None)
            return self.set_phase("blocked", "Idle, but waiting: " + "; ".join(reasons))
        self.state.setdefault("clear_since", now)
        if now - self.state["clear_since"] < self.config["clear_seconds"]:
            return self.set_phase("checking", "Idle and every check passes; confirming for a minute")
        self.begin_countdown()

    def begin_countdown(self):
        now = self.clock()
        seconds = self.config["countdown_minutes"] * 60
        prompt_id = sha256(f"{now}".encode()).hexdigest()[:12]
        self.state["prompt"] = {"id": prompt_id, "started": now, "deadline": now + seconds}
        self.state.pop("clear_since", None)
        self.inputs.clear()
        self.set_phase("countdown", f"Starting in {self.config['countdown_minutes']:g} minutes unless postponed")
        self.event("countdown", seconds=seconds)
        if not self.agent_alive():
            self.notify("Conversation Archive Processing",
                        f"The archive job will start in {self.config['countdown_minutes']:g} minutes. Open the "
                        "archive's Add & process page to postpone it.")

    def agent_alive(self):
        try:
            beat = json.loads((self.data / "scheduler-agent.json").read_text())
            return self.clock() - beat.get("at", 0) < 10
        except (OSError, ValueError):
            return False

    def tick_countdown(self):
        now = self.clock()
        prompt = self.state.get("prompt")
        if not prompt:  # Answered (not yet / skip) by a command.
            self.inputs.clear()
            return self.set_phase("watching", "")
        self.poll_input()
        if self.person_returned():
            self.state.pop("prompt", None)
            self.event("countdown_cancelled", reason="keyboard or mouse input")
            return self.set_phase("watching", "You returned, so the countdown was cancelled")
        if now < prompt["deadline"]:
            left = int(prompt["deadline"] - now)
            self.set_phase("countdown", f"Starting in {left // 60}:{left % 60:02d} unless postponed")
            return
        self.state.pop("prompt", None)
        reasons = self.blockers()
        if reasons:
            self.event("countdown_expired_unsafe", reasons=reasons)
            return self.set_phase("blocked", "Countdown ended, but waiting: " + "; ".join(reasons))
        self.start()

    # starting and stopping
    def start(self):
        self.set_phase("starting", "Asking BetterWorkspace to step back")
        self.event("starting")
        leases.hold(OWNER, "idle-time archive extraction", self.lease_root, now=self.clock())
        if self.mac.monitor_running() and not self.wait_for_monitor():
            leases.release_hold(OWNER, self.lease_root)
            return
        if self.mac.lm_instances() is None:
            self.controller.start_server()
        stray = self.controller.unload_own()
        if stray:
            self.event("unloaded_stray_instances", instances=stray)
        reasons = self.blockers()
        if reasons:
            return self.abort_start("Not safe to load the model: " + "; ".join(reasons), pressure=any(
                "pressure" in r or "swap" in r or "memory free" in r for r in reasons))
        self.load_and_run()

    def pulse(self):
        """Keep the menu-bar helper current, and take Pause or Cancel, while a step blocks the loop."""
        self.state["heartbeat"] = self.clock()
        for command in self.read_commands():
            self.apply(command)
        self.save()
        return bool(self.state.pop("cancel_start", False) or self.state.get("manual_pause"))

    def load_and_run(self):
        manual = self.state.get("manual", False)
        self.set_phase("starting", "Loading the model")
        began = self.monotonic()
        self.controller.begin_load()
        while True:
            done = self.controller.load_finished()
            if done is not None:
                break
            if self.pulse():
                self.controller.cancel_load()
                self.state.pop("manual_pause", None)
                return self.end_manual_wait("Cancelled while the model was loading") if manual else \
                    self.abort_start("Cancelled while the model was loading", pressure=False)
            self.poll_input()
            if not manual and self.person_returned():
                self.controller.cancel_load()
                self.inputs.clear()
                leases.release_hold(OWNER, self.lease_root)
                self.event("start_cancelled", reason="you returned while the model was loading")
                return self.set_phase("watching", "You returned while the model was loading; it was unloaded")
            if self.mac.pressure() >= (4 if manual else 2):
                self.controller.cancel_load()
                if manual:
                    self.count_pressure("memory pressure became critical while the model was loading")
                    return self.prepare_again("Memory pressure became critical while the model was loading")
                return self.abort_start("Memory pressure rose while the model was loading", pressure=True)
            if self.monotonic() - began > 180:
                self.controller.cancel_load()
                return self.fail_start("The model took more than 3 minutes to load")
            self.sleep(0.5)
        if not done:
            self.controller.cancel_load()
            return self.fail_start("LM Studio could not load the model")
        leases.lease(OWNER, INSTANCE, MODEL, self.lease_root, now=self.clock())
        self.controller.tolerate_warning = manual
        pid = self.controller.start_worker()
        left, total = self.controller.remaining()
        self.state.update(worker_pid=pid, run_started=self.clock(), last_renew=self.clock(), run_baseline=left,
                          remaining=left, total=total)
        for key in ("needs", "notified_needs", "prepare_since", "monitor_acked", "progress"):
            self.state.pop(key, None)
        self.state["last_run"] = {"started": self.clock(), "load_seconds": round(self.monotonic() - began, 1),
                                  "manual": manual}
        self.inputs.clear()
        self.event("running", worker=pid, load_seconds=round(self.monotonic() - began, 1), manual=manual)
        self.set_phase("running", "Reading recordings with the local model" + (" (started by you)" if manual else ""))

    def fail_start(self, reason):
        if self.state.get("manual"):
            self.notify("Conversation Archive Processing", reason + ". Processing did not start.")
            return self.end_manual_wait(reason)
        return self.abort_start(reason, pressure=False)

    # Start Now
    def begin_manual(self):
        now = self.clock()
        self.state.pop("prompt", None)
        for key in ("needs", "notified_needs", "monitor_acked", "cancel_start", "unload_foreign"):
            self.state.pop(key, None)
        self.state.update(manual=True, prepare_since=now, last_renew=now)
        self.event("start_now")
        leases.hold(OWNER, "archive processing you started", self.lease_root, now=now)
        stray = self.controller.unload_own()
        if stray:
            self.event("unloaded_stray_instances", instances=stray)
        self.checks.pop("prepare", None)
        self.set_phase("preparing", "Asking BetterWorkspace to step back")
        self.tick_preparing()

    def prepare_again(self, reason):
        """A manual run that had to stop for memory goes back to waiting, keeping BetterWorkspace paused."""
        if self.state.get("stopped"):
            self.notify("Conversation Archive Processing", self.state["stopped"] + ".")
            return self.end_manual_wait(self.state["stopped"])
        now = self.clock()
        leases.hold(OWNER, "archive processing you started", self.lease_root, now=now)
        self.state.update(prepare_since=now, last_renew=now)
        self.state.pop("notified_needs", None)
        self.checks.pop("prepare", None)
        self.set_phase("preparing", reason + "; waiting until it is safe to continue")

    def end_manual_wait(self, reason):
        leases.release_hold(OWNER, self.lease_root)
        for key in ("manual", "needs", "notified_needs", "prepare_since", "monitor_acked", "cancel_start",
                    "unload_foreign", "manual_pause"):
            self.state.pop(key, None)
        self.inputs.clear()
        self.event("start_now_ended", reason=reason)
        self.set_phase("watching", reason)

    def manual_blockers(self):
        """(things to wait for, things only the person can fix) before a manual run may load the model."""
        waits, needs = [], {"reasons": [], "models": [], "apps": []}
        now = self.clock()
        if self.mac.monitor_running():
            ack = leases.acknowledgements(self.lease_root, now=now).get(MONITOR_OWNER)
            if ack and ack.get("honoring") == OWNER and ack.get("released"):
                if not self.state.get("monitor_acked"):
                    self.state["monitor_acked"] = True
                    self.event("betterworkspace_paused")
            else:
                waits.append("Waiting for BetterWorkspace to finish its current task and step back")
        instances = self.mac.lm_instances()
        if instances is None:
            waits.append("Starting LM Studio's server")
        leased = {item.get("instance_id"): item.get("owner")
                  for item in leases.active("leases", self.lease_root, exclude=OWNER, now=now)}
        sizes = self.mac.lm_sizes() if instances else {}
        for instance in instances or []:
            if instance == INSTANCE or str(instance).startswith(INSTANCE + ":"):
                continue
            if instance in leased:
                needs["reasons"].append(f"{leased[instance]} is using {instance}")
            else:
                needs["models"].append({"id": instance, "gb": round((sizes.get(instance) or 0) / 1e9, 1)})
        if needs["models"]:
            needs["reasons"].append("LM Studio has another model loaded: " + ", ".join(
                f"{m['id']} ({m['gb']:g} GB)" if m["gb"] else m["id"] for m in needs["models"]))
        for item in leases.active("holds", self.lease_root, exclude=OWNER, now=now):
            needs["reasons"].append(f"{item.get('owner')} has asked apps to leave the Mac alone")
        pressure, free = self.mac.pressure(), self.mac.free_percent()
        wanted = self.config["min_free_percent_to_start"]
        if pressure >= 4 or free < wanted:
            needs["reasons"].append(f"Not enough free memory to load the model ({free}% free, needs {wanted}%)"
                                    if free < wanted else "macOS memory pressure is critical")
            needs["apps"] = self.mac.memory_apps()
        self.state["last_check"] = {"at": now, "pressure": pressure, "free_percent": free, "lm_instances": instances,
                                    "reasons": waits + needs["reasons"]}
        return waits, (needs if needs["reasons"] else None)

    def tick_preparing(self):
        now = self.clock()
        if self.state.pop("cancel_start", False) or self.state.pop("manual_pause", None):
            return self.end_manual_wait("Start cancelled by you")
        if now - self.state.get("prepare_since", now) > self.config["manual_wait_minutes"] * 60:
            reason = (f"Gave up after {self.config['manual_wait_minutes']:g} minutes: " +
                      "; ".join((self.state.get("last_check") or {}).get("reasons") or ["it never became safe"]))
            self.notify("Conversation Archive Processing", reason)
            return self.end_manual_wait(reason)
        if now - self.state.get("last_renew", 0) >= 20:
            leases.hold(OWNER, "archive processing you started", self.lease_root, now=now)
            self.state["last_renew"] = now
        eject = self.state.pop("unload_foreign", None)
        if eject:
            self.unload_foreign(eject)
            self.checks.pop("prepare", None)
        if now - self.checks.get("prepare", 0) < 3:
            return
        self.checks["prepare"] = now
        if self.mac.lm_instances() is None and now - self.checks.get("server", 0) > 60:
            self.checks["server"] = now
            self.controller.start_server()
        waits, needs = self.manual_blockers()
        if needs:
            self.state["needs"] = needs
            self.set_phase("needs_you", "; ".join(needs["reasons"]))
            signature = sorted(m["id"] for m in needs["models"]) + sorted(a["name"] for a in needs["apps"])
            if signature and signature != self.state.get("notified_needs"):
                self.state["notified_needs"] = signature
                self.event("needs_you", reasons=needs["reasons"], apps=[a["name"] for a in needs["apps"]])
                self.notify("Archive processing is waiting for you", needs_message(needs))
            return
        self.state.pop("needs", None)
        if waits:
            return self.set_phase("preparing", "; ".join(waits))
        self.load_and_run()

    def unload_foreign(self, instances):
        """Eject other apps' models, only because you asked to, and never one another app has leased."""
        leased = {item.get("instance_id") for item in leases.active("leases", self.lease_root, exclude=OWNER,
                                                                     now=self.clock())}
        loaded = set(self.mac.lm_instances() or [])
        ejected = [i for i in instances if i in loaded and i not in leased and i != INSTANCE]
        for instance in ejected:
            self.controller.unload_instance(instance)
        self.event("ejected_at_your_request", instances=ejected)

    def wait_for_monitor(self):
        deadline = self.clock() + self.config["monitor_ack_seconds"]
        while self.clock() < deadline:
            ack = leases.acknowledgements(self.lease_root, now=self.clock()).get(MONITOR_OWNER)
            if ack and ack.get("honoring") == OWNER and ack.get("released"):
                self.event("betterworkspace_paused")
                return True
            leases.hold(OWNER, "idle-time archive extraction", self.lease_root, now=self.clock())
            self.set_phase("starting", "Waiting for BetterWorkspace to finish its current task and step back")
            if self.pulse():
                self.abort_start("Cancelled before processing started", pressure=False)
                return False
            self.poll_input()
            if self.person_returned():
                self.inputs.clear()
                self.event("start_cancelled", reason="you returned while BetterWorkspace was stepping back")
                self.set_phase("watching", "You returned before processing started")
                return False
            self.sleep(1)
        self.abort_start("BetterWorkspace's AgentMonitor did not step back in time", pressure=False)
        return False

    def abort_start(self, reason, *, pressure):
        leases.release_hold(OWNER, self.lease_root)
        minutes = self.config["pressure_cooldown_minutes" if pressure else "start_failure_cooldown_minutes"]
        self.state["cooldown_until"] = self.clock() + minutes * 60
        self.state["cooldown_reason"] = reason
        self.event("start_aborted", reason=reason, cooldown_minutes=minutes)
        if pressure:
            self.count_pressure(reason)
        self.set_phase("cooldown", reason)

    def count_pressure(self, reason):
        self.state["pressure_pauses"] = self.state.get("pressure_pauses", 0) + 1
        if self.state["pressure_pauses"] >= self.config["max_pressure_pauses"]:
            self.state["stopped"] = (f"Stopped after {self.state['pressure_pauses']} memory-pressure pauses in a row "
                                     f"(last: {reason})")

    def tick_running(self):
        now = self.clock()
        manual = self.state.get("manual", False)
        self.poll_input()
        if not manual and self.person_returned():
            return self.pause("you returned", cooldown=0)
        if self.state.get("manual_pause"):
            return self.pause("paused by you", cooldown=0)
        if not manual and not self.config["enabled"]:
            return self.pause("automatic processing was turned off", cooldown=0)
        code = self.controller.worker_exit()
        if code is not None:
            return self.worker_finished(code)
        if now - self.checks.get("pressure", 0) >= 2:
            self.checks["pressure"] = now
            level = self.mac.pressure()
            if level >= (4 if manual else 2):
                return self.pause("macOS memory pressure " + ("became critical" if manual else "rose"),
                                  cooldown=0 if manual else self.config["pressure_cooldown_minutes"], pressure=True,
                                  then_prepare=manual)
            if self.mac.free_percent() < 8:
                return self.pause("memory nearly full", cooldown=0 if manual else
                                  self.config["pressure_cooldown_minutes"], pressure=True, then_prepare=manual)
            self.state["memory_tight"] = level >= 2
        if now - self.checks.get("others", 0) >= 10:
            self.checks["others"] = now
            instances = self.mac.lm_instances() or []
            foreign = [i for i in instances if i != INSTANCE and not str(i).startswith(INSTANCE + ":")]
            if foreign:
                return self.pause("another LM Studio model was loaded (" + ", ".join(foreign) + ")",
                                  cooldown=0 if manual else self.config["start_failure_cooldown_minutes"],
                                  then_prepare=manual)
            if not manual and self.mac.display_kept_awake():
                return self.pause("an app started keeping the display awake", cooldown=0)
        if not manual and now - self.checks.get("agents", 0) >= 15:
            self.checks["agents"] = now
            busy = self.mac.agents()
            if busy:
                return self.pause("; ".join(busy), cooldown=0)
        if now - self.state.get("last_renew", 0) >= 20:
            leases.hold(OWNER, "idle-time archive extraction", self.lease_root, now=now)
            leases.lease(OWNER, INSTANCE, MODEL, self.lease_root, now=now)
            self.state["last_renew"] = now
        if now - self.checks.get("remaining", 0) >= 15:
            self.checks["remaining"] = now
            left, total = self.controller.remaining()
            if left is not None:
                self.state["remaining"], self.state["total"] = left, total
                self.state["progress"] = progress(self.state, now)

    def worker_finished(self, code):
        manual = self.state.get("manual", False)
        if code == 0:
            self.event("segment_finished")
            self.state["pressure_pauses"] = 0
            left, _ = self.controller.remaining()
            if left and (manual or self.mac.idle_seconds() >= self.config["idle_minutes"] * 60 and not self.blockers(
                    for_start=False)):
                pid = self.controller.start_worker()  # Keep the loaded model for the next segment.
                self.state["worker_pid"] = pid
                return self.event("next_segment", worker=pid)
            if manual and not left:
                self.notify("Conversation Archive Processing", "Every recording has been read.")
            return self.pause("segment finished" if left else "every recording has been read", cooldown=0)
        if code == 75:
            return self.pause("the worker's own memory guard asked to pause",
                              cooldown=0 if manual else self.config["pressure_cooldown_minutes"], pressure=True,
                              then_prepare=manual)
        if manual:
            self.notify("Conversation Archive Processing", f"The worker stopped unexpectedly (exit {code}). See "
                        "worker.log in ~/Library/Logs/BetterWorkspace/conversation-archive-scheduler/.")
        return self.pause(f"the worker stopped unexpectedly (exit {code})",
                          cooldown=self.config["start_failure_cooldown_minutes"])

    def pause(self, reason, *, cooldown=0, pressure=False, then_prepare=False):
        begin = self.monotonic()
        self.set_phase("pausing", reason)
        self.save()
        # Signal the worker first so it stops submitting, then unload at once: requests still in flight fail
        # immediately instead of finishing, and the worker leaves their chunks unrecorded.
        self.controller.signal_worker()
        unloaded = self.controller.unload_own()
        unloaded_at = round(self.monotonic() - begin, 1)
        worker = self.controller.stop_worker()
        if self.controller.awake and self.controller.awake.poll() is None:
            self.controller.awake.terminate()
        leases.release_lease(OWNER, self.lease_root)
        if not then_prepare:
            leases.release_hold(OWNER, self.lease_root)
        seconds = round(self.monotonic() - begin, 1)
        for key in ("worker_pid", "clear_since", "memory_tight", "progress"):
            self.state.pop(key, None)
        run = self.state.get("last_run") or {}
        run.update(ended=self.clock(), reason=reason, stop_seconds=seconds, model_unloaded_after=unloaded_at,
                   worker=worker)
        self.state["last_run"] = run
        if cooldown:
            self.state["cooldown_until"] = self.clock() + cooldown * 60
            self.state["cooldown_reason"] = f"Paused because {reason}"
        if pressure:
            self.count_pressure(reason)
        self.inputs.clear()
        self.event("paused", reason=reason, stop_seconds=seconds, worker=worker, unloaded=unloaded)
        self.controller.regroup()
        if then_prepare:
            return self.prepare_again(f"Paused because {reason}")
        self.state.pop("manual", None)
        self.set_phase("watching", f"Paused because {reason} (stopped in {seconds} s)")

    def recover(self):
        """At startup: clean up after a crash without repeating or losing work."""
        stopped = self.controller.adopt_orphans()
        unloaded = self.controller.unload_own()
        leases.release_lease(OWNER, self.lease_root)
        leases.release_hold(OWNER, self.lease_root)
        if stopped or unloaded or self.state.get("phase") in {"running", "starting", "pausing"}:
            self.event("recovered", workers=stopped, unloaded=unloaded, previous=self.state.get("phase"))
        boot = boot_time()
        if boot and self.state.get("started", 0) < boot:
            self.state.pop("suppressed_until", None)  # A new login session.
        self.state["started"] = self.clock()
        for key in ("prompt", "manual", "needs", "notified_needs", "prepare_since", "monitor_acked", "start_now",
                    "cancel_start", "unload_foreign", "progress", "memory_tight"):
            self.state.pop(key, None)
        self.set_phase("watching", "")
        self.save()

    def run_forever(self):
        self.recover()
        while True:
            self.tick()
            fast = self.state["phase"] in {"running", "countdown"} | PREPARING
            for _ in range(1 if fast else 5):  # Commands (Start Now, Pause) are taken within a second.
                self.sleep(1)
                if any(self.commands.glob("*.json")):
                    break


PREPARING = {"preparing", "needs_you"}


def progress(state, now):
    """Recordings read so far and in this run, the rate, and the time left at that rate."""
    left, total = state.get("remaining"), state.get("total")
    if left is None or not total:
        return None
    run = max(0, (state.get("run_baseline") or left) - left)
    hours = max(0.0, now - (state.get("run_started") or now)) / 3600
    rate = run / hours if hours >= 0.05 and run else None
    return {"done": total - left, "total": total, "percent": round(100 * (total - left) / total, 1),
            "this_run": run, "per_hour": round(rate, 1) if rate else None,
            "hours_left": round(left / rate, 1) if rate else None}


def needs_message(needs):
    parts = []
    if needs.get("models"):
        parts.append("Eject " + ", ".join(m["id"] for m in needs["models"]) + " in LM Studio (or from the menu-bar "
                     "icon)")
    if needs.get("apps"):
        parts.append("close " + ", ".join(a["name"] for a in needs["apps"][:3]))
    others = [r for r in needs.get("reasons", []) if not r.startswith(("LM Studio has", "Not enough free"))]
    text = (" and ".join(parts) + " to continue." if parts else "") or "; ".join(others)
    return text[0].upper() + text[1:] if text else "Something is in the way; see the menu-bar icon."


def boot_time():
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
        return int(re.search(r"sec = (\d+)", out)[1])
    except (OSError, TypeError, subprocess.SubprocessError):
        return None


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(data, indent=1, default=str))
    os.replace(temporary, path)


def post_notification(title, text):
    """A banner without buttons, used only when the menu-bar helper is not running."""
    script = f'display notification {json.dumps(text)} with title {json.dumps(title)}'
    subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, timeout=10)


def send_command(action, data=DATA, **fields):
    folder = Path(data) / "scheduler-commands"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{time.time():.6f}-{os.getpid()}.json"
    _atomic(folder / name, {"action": action, **fields})
    return name


def status(data=DATA):
    try:
        state = json.loads((Path(data) / "scheduler-state.json").read_text())
    except (OSError, ValueError):
        return {"phase": "not running", "reason": "The scheduler has not started", "running": False, "installed": False}
    state["installed"] = True
    state["running"] = time.time() - state.get("heartbeat", 0) < 30 and _alive(state.get("pid") or -1)
    try:
        state["agent"] = json.loads((Path(data) / "scheduler-agent.json").read_text())
        state["agent"]["running"] = time.time() - state["agent"].get("at", 0) < 10
    except (OSError, ValueError):
        state["agent"] = {"running": False}
    return state


def main(db_path):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / "scheduler.log"
    if log_path.exists() and log_path.stat().st_size > 2_000_000:
        os.replace(log_path, log_path.with_suffix(".1.log"))

    def log(text):
        with log_path.open("a") as handle:
            handle.write(f"{now_iso()} {text}\n")

    lock = open(DATA / "scheduler.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # One scheduler at a time; released when it exits.
    except OSError:
        raise SystemExit("Another scheduler is already running")
    controller = Controller(db_path, DEFAULTS, log)
    scheduler = Scheduler(Mac(), controller, log=log)

    def stop(*_):
        if scheduler.state.get("phase") in {"running", "starting"}:
            scheduler.pause("the scheduler was stopped", cooldown=0)
            scheduler.save()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log(f"scheduler started (pid {os.getpid()})")
    scheduler.run_forever()
