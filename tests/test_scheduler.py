"""The idle scheduler's decisions, with a fake Mac, a fake worker and a fake clock (no model is ever loaded)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
import json
import time
import unittest

from conversation_archive import leases, scheduler, themes
from conversation_archive.scheduler import INSTANCE, OWNER, Scheduler, agent_activity


class Clock:
    def __init__(self):
        self.wall, self.mono = 1_800_000_000.0, 1000.0
        self.on_sleep = None

    def time(self):
        return self.wall

    def monotonic(self):
        return self.mono

    def sleep(self, seconds):
        self.wall += seconds
        self.mono += seconds
        if self.on_sleep:
            self.on_sleep()

    def advance(self, seconds):
        self.sleep(seconds)

    def slept(self, seconds):
        self.wall += seconds  # The Mac slept: wall time moves, monotonic time does not.


class FakeMac:
    def __init__(self, clock):
        self.clock = clock
        self.last_input = clock.wall - 3600
        self.pressure_level, self.free, self.swap, self.ac = 1, 70, 0.0, True
        self.display, self.busy, self.cpu, self.instances, self.monitor = [], [], 0.2, [], False
        self.apps = [{"name": "Safari", "mb": 1400}, {"name": "ChatGPT", "mb": 600}]

    def type_key(self):
        self.last_input = self.clock.wall

    def idle_seconds(self):
        return self.clock.wall - self.last_input

    def pressure(self):
        return self.pressure_level

    def free_percent(self):
        return self.free

    def swap_growth_mb(self):
        return self.swap

    def on_ac_power(self):
        return self.ac

    def display_kept_awake(self):
        return self.display

    def agents(self):
        return list(self.busy)

    def cores(self):
        return self.cpu

    def lm_instances(self):
        return list(self.instances)

    def monitor_running(self):
        return self.monitor

    def lm_sizes(self):
        return {i: 7_151_066_820 for i in self.instances}

    def memory_apps(self):
        return list(self.apps)


class FakeController:
    def __init__(self, mac):
        self.mac = mac
        self.config = None
        self.left = 100
        self.loads = self.workers = self.signals = 0
        self.exit_code = None
        self.awake = None
        self.loading = False
        self.orphans = []

    def remaining(self):
        return self.left, 4338

    def start_server(self):
        pass

    def unload_own(self):
        own = [i for i in self.mac.instances if i == INSTANCE]
        self.mac.instances = [i for i in self.mac.instances if i != INSTANCE]
        return own

    def begin_load(self):
        self.loads += 1
        self.loading = True

    def load_finished(self):
        self.loading = False
        self.mac.instances.append(INSTANCE)
        return True

    def cancel_load(self):
        self.unload_own()

    def unload_instance(self, instance):
        self.mac.instances = [i for i in self.mac.instances if i != instance]

    def start_worker(self):
        self.workers += 1
        self.exit_code = None
        return 4242

    def worker_exit(self):
        return self.exit_code

    def signal_worker(self):
        self.signals += 1

    def stop_worker(self, timeout=8.0):
        return "stopped"

    def adopt_orphans(self):
        return self.orphans

    def regroup(self):
        pass


class Harness(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "data"
        self.leases = Path(temp.name) / "leases"
        self.clock = Clock()
        self.mac = FakeMac(self.clock)
        self.controller = FakeController(self.mac)
        self.notes = []
        self.scheduler = self.make()

    def make(self):
        return Scheduler(self.mac, self.controller, data=self.data, clock=self.clock.time,
                         monotonic=self.clock.monotonic, sleep=self.clock.sleep, lease_root=self.leases,
                         notify=lambda title, text: self.notes.append(text))

    def run_for(self, seconds, step=5):
        for _ in range(int(seconds / step)):
            self.scheduler.tick()
            self.clock.advance(step)

    def to_countdown(self):
        self.run_for(90)
        self.assertEqual(self.scheduler.state["phase"], "countdown")

    def phase(self):
        return self.scheduler.state["phase"]


class SchedulerTests(Harness):

    # 1
    def test_active_computer_never_starts(self):
        for _ in range(40):
            self.mac.type_key()
            self.scheduler.tick()
            self.clock.advance(30)
        self.assertEqual(self.phase(), "watching")
        self.assertEqual(self.controller.loads, 0)

    # 2, 3
    def test_busy_codex_or_claude_blocks_even_when_idle(self):
        for reason in ("Codex is working (rollout)", "Claude Code is running a command"):
            self.mac.busy = [reason]
            self.run_for(600)
            self.assertEqual(self.phase(), "blocked")
            self.assertIn(reason, self.scheduler.state["reason"])
            self.assertEqual(self.controller.loads, 0)
        self.mac.busy = []
        self.run_for(30)
        self.assertEqual(self.phase(), "checking", "checks must pass for a full minute (hysteresis)")
        self.run_for(90)
        self.assertEqual(self.phase(), "countdown")

    def test_other_blockers(self):
        for change, text in ((lambda: setattr(self.mac, "ac", False), "battery"),
                             (lambda: setattr(self.mac, "pressure_level", 2), "pressure"),
                             (lambda: setattr(self.mac, "free", 30), "memory free"),
                             (lambda: setattr(self.mac, "display", ["Safari"]), "display awake"),
                             (lambda: setattr(self.mac, "instances", ["qwen/qwen3.5-9b"]), "another model"),
                             (lambda: setattr(self.mac, "cpu", 4.0), "CPU cores")):
            self.mac.__init__(self.clock)
            change()
            self.run_for(120)
            self.assertEqual(self.phase(), "blocked", text)
            self.assertIn(text, self.scheduler.state["reason"])
        self.mac.__init__(self.clock)
        leases.hold("better-workspace", "its own work", self.leases, now=self.clock.wall)
        self.run_for(120)
        self.assertIn("leave the Mac alone", self.scheduler.state["reason"])

    # 4
    def test_idle_and_quiet_shows_a_countdown(self):
        self.to_countdown()
        prompt = self.scheduler.state["prompt"]
        self.assertEqual(prompt["deadline"] - prompt["started"], 300)
        self.assertTrue(self.notes, "without the menu-bar helper a banner is posted")
        self.clock.on_sleep = lambda: (self.data / "scheduler-agent.json").write_text(json.dumps({"at": self.clock.wall}))
        self.notes.clear()
        self.scheduler.state.update(phase="watching")
        self.scheduler.state.pop("prompt")
        self.scheduler.state.pop("clear_since", None)
        self.run_for(90)
        self.assertEqual(self.notes, [], "the helper shows the panel instead of a banner")

    # 5
    def test_not_yet_postpones(self):
        self.to_countdown()
        scheduler.send_command("not_yet", data=self.data, minutes=30, prompt=self.scheduler.state["prompt"]["id"])
        self.run_for(10)
        self.assertEqual(self.phase(), "postponed")
        self.run_for(25 * 60, step=30)
        self.assertEqual(self.phase(), "postponed")
        self.run_for(8 * 60, step=30)
        self.assertEqual(self.phase(), "countdown")
        stale = scheduler.send_command("not_yet", data=self.data, minutes=60, prompt="an-old-prompt")
        self.run_for(5)
        self.assertEqual(self.phase(), "countdown", "an answer to an earlier countdown is ignored")

    # 6
    def test_dont_start_this_session_suppresses_until_wake(self):
        self.to_countdown()
        scheduler.send_command("skip_session", data=self.data)
        self.run_for(10)
        self.assertEqual(self.phase(), "suppressed")
        self.run_for(3 * 3600, step=60)
        self.assertEqual(self.phase(), "suppressed")
        self.clock.slept(8 * 3600)  # Overnight sleep.
        self.scheduler.tick()
        self.assertNotIn("suppressed_until", self.scheduler.state)
        self.run_for(90)
        self.assertEqual(self.phase(), "countdown")

    # 7, 10
    def test_countdown_expiry_starts_after_betterworkspace_steps_back(self):
        self.mac.monitor = True

        def monitor_acknowledges():
            if leases.active("holds", self.leases, now=self.clock.wall):
                leases.acknowledge(scheduler.MONITOR_OWNER, OWNER, True, self.leases, now=self.clock.wall)
        self.clock.on_sleep = monitor_acknowledges
        self.to_countdown()
        self.run_for(310, step=1)
        self.assertEqual(self.phase(), "running")
        self.assertEqual((self.controller.loads, self.controller.workers), (1, 1))
        self.assertEqual(self.mac.instances, [INSTANCE])
        self.assertEqual(leases.active("leases", self.leases, now=self.clock.wall)[0]["instance_id"], INSTANCE)
        self.assertTrue(leases.active("holds", self.leases, now=self.clock.wall), "BetterWorkspace stays paused")
        self.run_for(300, step=1)
        self.assertTrue(leases.active("holds", self.leases, now=self.clock.wall), "the hold is renewed while running")
        self.mac.type_key()
        self.scheduler.tick()
        self.clock.advance(1)
        self.mac.type_key()
        self.scheduler.tick()
        self.assertEqual(self.phase(), "watching")
        self.assertEqual(leases.active("holds", self.leases, now=self.clock.wall), [], "BetterWorkspace resumes")
        self.assertEqual(leases.active("leases", self.leases, now=self.clock.wall), [])
        self.assertEqual(self.mac.instances, [], "only the job's own model is unloaded")

    def test_no_acknowledgement_from_betterworkspace_postpones(self):
        self.mac.monitor = True
        self.to_countdown()
        self.run_for(310, step=1)
        self.assertEqual(self.phase(), "cooldown")
        self.assertIn("did not step back", self.scheduler.state["reason"])
        self.assertEqual(self.controller.loads, 0)
        self.assertEqual(leases.active("holds", self.leases, now=self.clock.wall), [])

    # 8
    def test_returning_during_countdown_cancels_it(self):
        self.to_countdown()
        self.mac.type_key()
        self.scheduler.tick()
        self.clock.advance(1)
        self.mac.type_key()
        self.scheduler.tick()
        self.assertEqual(self.phase(), "watching")
        self.assertNotIn("prompt", self.scheduler.state)

    # 9
    def test_returning_during_extraction_pauses_and_releases_memory(self):
        self.mac.instances = ["google/gemma-4-12b-qat"]  # Another app's model blocks the start...
        self.run_for(120)
        self.assertEqual(self.phase(), "blocked")
        self.mac.instances = []
        self.to_countdown()
        self.run_for(301, step=1)
        self.assertEqual(self.phase(), "running")
        self.mac.type_key()  # One bump of the mouse is not a return.
        self.run_for(1, step=1)
        self.run_for(3, step=1)
        self.assertEqual(self.phase(), "running")
        for _ in range(2):
            self.mac.type_key()
            self.scheduler.tick()
            self.clock.advance(1)
        self.assertEqual(self.phase(), "watching")
        self.assertEqual(self.controller.signals, 1)
        self.assertEqual(self.mac.instances, [])
        self.assertEqual(self.scheduler.state["last_run"]["reason"], "you returned")

    # 11
    def test_memory_pressure_pauses_with_cooldown_and_stops_after_three(self):
        for attempt in range(1, 4):
            self.scheduler.state.pop("cooldown_until", None)
            self.mac.last_input = self.clock.wall - 3600
            self.to_countdown()
            self.run_for(301, step=1)
            self.assertEqual(self.phase(), "running")
            self.mac.pressure_level = 2
            self.run_for(3, step=1)
            self.mac.pressure_level = 1
            self.assertEqual(self.scheduler.state["pressure_pauses"], attempt)
            self.run_for(10)
            self.assertEqual(self.phase(), "stopped" if attempt == 3 else "cooldown")
        self.run_for(7200, step=60)
        self.assertEqual(self.phase(), "stopped", "no automatic retries after repeated pressure")
        scheduler.send_command("resume", data=self.data)
        self.run_for(120)
        self.assertEqual(self.phase(), "countdown")

    def test_pressure_while_loading_cancels_the_load(self):
        self.to_countdown()
        self.controller.load_finished = lambda: None  # Still loading...
        original = self.clock.sleep

        def pressure_rises(seconds):
            original(seconds)
            self.mac.pressure_level = 2
        self.scheduler.sleep = pressure_rises
        self.run_for(301, step=1)
        self.assertEqual(self.phase(), "cooldown")
        self.assertEqual(self.controller.workers, 0)

    # 12
    def test_sleep_during_a_run_pauses_and_state_stays_consistent(self):
        self.to_countdown()
        scheduler.send_command("start_now", data=self.data)
        self.run_for(2, step=1)
        self.clock.slept(3600)
        self.scheduler.tick()
        self.assertEqual(self.phase(), "watching")
        self.assertEqual(self.scheduler.state["last_run"]["reason"], "the Mac slept")
        self.assertEqual(leases.active("holds", self.leases, now=self.clock.wall), [])

    # 13
    def test_restart_after_a_crash_cleans_up_without_duplicating_work(self):
        self.to_countdown()
        scheduler.send_command("start_now", data=self.data)
        self.run_for(2, step=1)
        self.assertEqual(self.phase(), "running")
        self.controller.orphans = [4242]
        again = self.make()  # The scheduler process died and launchd started a new one.
        self.assertEqual(again.state["phase"], "running")
        with mock.patch.object(scheduler, "boot_time", return_value=None):
            again.recover()
        self.assertEqual(again.state["phase"], "watching")
        self.assertEqual(self.mac.instances, [])
        self.assertEqual(self.controller.workers, 1, "the old worker is stopped, not joined by a second one")
        self.assertEqual(again.state["history"][0]["event"], "recovered")

    def test_disable_and_settings(self):
        scheduler.send_command("set", data=self.data, idle_minutes=20, countdown_minutes=2)
        scheduler.send_command("disable", data=self.data)
        self.run_for(1200)
        self.assertEqual(self.phase(), "disabled")
        scheduler.send_command("enable", data=self.data)
        self.run_for(90)
        self.assertEqual(self.phase(), "countdown")
        prompt = self.scheduler.state["prompt"]
        self.assertEqual(prompt["deadline"] - prompt["started"], 120)
        self.assertEqual(json.loads((self.data / "scheduler.json").read_text())["idle_minutes"], 20)


class ActivityTests(unittest.TestCase):
    def test_idle_sessions_are_not_activity_but_working_ones_are(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            (home / ".claude/sessions").mkdir(parents=True)
            rollout = home / ".codex/sessions/2026/11/22/rollout-2026-11-22T01-00-00-abc.jsonl"
            rollout.parent.mkdir(parents=True)
            rows = [(10, 1, 0.0, "claude -c"), (11, 10, 0.0, "caffeinate -i -t 300"),
                    (20, 1, 0.3, "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex app-server"),
                    (21, 20, 0.0, "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node_repl")]
            (home / ".claude/sessions/10.json").write_text(json.dumps({"pid": 10, "status": "idle", "name": "x"}))
            rollout.write_text('{"type":"event_msg","payload":{"type":"task_started"}}\n'
                               '{"type":"event_msg","payload":{"type":"task_complete"}}\n')
            now = time.time()
            self.assertEqual(agent_activity(rows, home, now), [])
            (home / ".claude/sessions/10.json").write_text(json.dumps({"pid": 10, "status": "busy", "name": "x"}))
            self.assertEqual(agent_activity(rows, home, now), ["Claude Code is working (x)"])
            (home / ".claude/sessions/10.json").write_text(json.dumps({"pid": 99, "status": "busy"}))
            self.assertEqual(agent_activity(rows, home, now), [], "a dead session's file is ignored")
            with rollout.open("a") as handle:
                handle.write('{"type":"event_msg","payload":{"type":"task_started"}}\n')
            self.assertEqual(agent_activity(rows, home, now), ["Codex is working (2026-11-22T01-00-00)"])
            rollout.write_text('{"type":"event_msg","payload":{"type":"task_complete"}}\n')
            busy = rows + [(30, 21, 0.0, "/bin/zsh -lc npm test"), (40, 1, 85.0, "/usr/bin/xcodebuild test")]
            self.assertEqual(agent_activity(busy, home, now), ["Codex is running a command", "xcodebuild is running"])
            self.assertEqual(agent_activity(None, home, now), ["could not list processes"])


class WorkerStopTests(unittest.TestCase):
    def test_a_stopped_run_keeps_completed_chunks_and_the_next_run_does_not_redo_them(self):
        from conversation_archive.db import connect, migrate
        from conversation_archive.ingest import ingest
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            for day in range(1, 5):
                base = source / "Jordan_M_1_of_1" / f"2024-01-0{day}_12-00-00_PST_Alex_R"
                base.mkdir(parents=True)
                (base / f"{base.name}.json").write_text(json.dumps({"segments": [
                    {"id": 0, "start": 0, "end": 5, "text": f"a heist movie where the crew relives night {day}"}]}))
            database = root / "db" / "archive.sqlite"
            migrate(database)
            db = connect(database)
            self.addCleanup(db.close)
            ingest(db, source, lambda _: None)
            calls = []

            def answer(model, text, *_):
                calls.append(model)
                if len(calls) == 2:
                    themes.STOP_REQUESTED.set()  # The scheduler pauses after the second request was sent.
                return {"content": json.dumps({"items": []}), "finish": "stop", "max_tokens": 2600}
            try:
                with mock.patch.object(themes, "call_with_retry", side_effect=answer):
                    with self.assertRaises(themes.YieldMachine):
                        themes.run(db, lambda _: None, workers=1, served_as=INSTANCE)
            finally:
                themes.STOP_REQUESTED.clear()
            self.assertEqual(set(calls), {INSTANCE}, "requests go to the private instance")
            done = db.execute("SELECT count(*) FROM theme_chunk WHERE status='complete'").fetchone()[0]
            self.assertGreaterEqual(done, 1)
            self.assertEqual(db.execute("SELECT count(*) FROM theme_chunk WHERE status='failed'").fetchone()[0], 0)
            calls.clear()
            with mock.patch.object(themes, "call_with_retry", side_effect=answer):
                themes.run(db, lambda _: None, workers=1)
            self.assertEqual(len(calls), 4 - done, "completed chunks are not requested again")
            self.assertEqual(db.execute("SELECT count(*) FROM stage WHERE name='themes' AND status='complete'")
                             .fetchone()[0], 4)



class StartNowTests(Harness):
    """Start Now is a manual run: it starts while you use the Mac and tells you what is in the way."""

    def start_now(self, seconds=4):
        scheduler.send_command("start_now", data=self.data)
        self.run_for(seconds, step=1)

    def holds(self):
        return leases.active("holds", self.leases, now=self.clock.wall)

    def test_start_now_starts_while_you_are_using_the_mac(self):
        self.mac.type_key()
        self.mac.busy, self.mac.cpu, self.mac.ac, self.mac.display = ["Claude Code is working (x)"], 4.0, False, ["Safari"]
        self.run_for(30)
        self.assertEqual(self.phase(), "watching")
        self.start_now()
        self.assertEqual(self.phase(), "running")
        self.assertTrue(self.controller.tolerate_warning, "a run you started rides out warning-level pressure")
        self.assertTrue(self.holds(), "BetterWorkspace is paused while it works")
        for _ in range(5):
            self.mac.type_key()
            self.run_for(1, step=1)
        self.mac.pressure_level = 2
        self.run_for(60, step=1)
        self.assertEqual(self.phase(), "running", "typing, busy agents and warning pressure do not stop it")
        self.assertTrue(self.scheduler.state["memory_tight"])
        scheduler.send_command("pause", data=self.data)
        self.run_for(2, step=1)
        self.assertEqual(self.phase(), "paused")
        self.assertNotIn("manual", self.scheduler.state)
        self.assertEqual(self.holds(), [], "BetterWorkspace continues afterwards")

    def test_start_now_waits_for_betterworkspace_to_step_back(self):
        self.mac.monitor = True
        self.start_now()
        self.assertEqual(self.phase(), "preparing")
        self.assertIn("BetterWorkspace", self.scheduler.state["reason"])
        self.assertTrue(self.holds())
        leases.acknowledge(scheduler.MONITOR_OWNER, OWNER, True, self.leases, now=self.clock.wall)
        self.run_for(4, step=1)
        self.assertEqual(self.phase(), "running")
        self.assertEqual(self.notes, [], "waiting for BetterWorkspace needs nothing from you")

    def test_start_now_tells_you_what_to_close_and_continues_by_itself(self):
        self.mac.instances, self.mac.free = ["google/gemma-4-12b-qat"], 25
        self.start_now()
        self.assertEqual(self.phase(), "needs_you")
        needs = self.scheduler.state["needs"]
        self.assertEqual(needs["models"], [{"id": "google/gemma-4-12b-qat", "gb": 7.2}])
        self.assertEqual([a["name"] for a in needs["apps"]], ["Safari", "ChatGPT"])
        self.assertEqual(len(self.notes), 1)
        self.assertIn("Eject google/gemma-4-12b-qat", self.notes[0])
        self.assertIn("Safari", self.notes[0])
        self.run_for(60, step=1)
        self.assertEqual(len(self.notes), 1, "one notification per set of things in the way")
        scheduler.send_command("unload_foreign", data=self.data, instances=["google/gemma-4-12b-qat"])
        self.run_for(4, step=1)
        self.assertEqual(self.mac.instances, [], "ejected because you asked")
        self.assertEqual(self.phase(), "needs_you", "memory is still short")
        self.mac.free = 60  # You closed Safari.
        self.run_for(4, step=1)
        self.assertEqual(self.phase(), "running")
        self.assertNotIn("needs", self.scheduler.state)

    def test_a_model_another_app_leased_is_never_ejected(self):
        self.mac.instances = ["other-app-model"]
        leases.lease("someone-else", "other-app-model", "x", self.leases, now=self.clock.wall, seconds=10_000)
        self.start_now()
        self.assertEqual(self.scheduler.state["needs"]["models"], [])
        scheduler.send_command("unload_foreign", data=self.data, instances=["other-app-model"])
        self.run_for(4, step=1)
        self.assertEqual(self.mac.instances, ["other-app-model"])

    def test_cancel_and_giving_up_release_betterworkspace(self):
        self.mac.free = 20
        self.start_now()
        self.assertEqual(self.phase(), "needs_you")
        scheduler.send_command("cancel", data=self.data)
        self.run_for(2, step=1)
        self.assertNotIn(self.phase(), scheduler.PREPARING)
        self.assertEqual(self.holds(), [])
        self.start_now()
        self.run_for(31 * 60, step=5)
        self.assertNotIn(self.phase(), scheduler.PREPARING)
        ended = [e for e in self.scheduler.state["history"] if e["event"] == "start_now_ended"][0]
        self.assertIn("Gave up after 30 minutes", ended["reason"])
        self.assertIn("Gave up after 30 minutes", self.notes[-1])
        self.assertEqual(self.holds(), [])
        self.assertEqual(self.controller.loads, 0)

    def test_critical_pressure_unloads_then_waits_and_resumes(self):
        self.start_now()
        self.assertEqual(self.phase(), "running")
        self.mac.pressure_level, self.mac.free = 4, 20
        self.run_for(3, step=1)
        self.assertIn(self.phase(), {"preparing", "needs_you"})
        self.assertEqual(self.mac.instances, [], "the model was unloaded to give memory back")
        self.assertTrue(self.holds(), "BetterWorkspace stays paused while it waits to continue")
        self.mac.pressure_level, self.mac.free = 1, 60
        self.run_for(4, step=1)
        self.assertEqual(self.phase(), "running")
        self.assertEqual(self.controller.loads, 2)

    def test_start_now_during_an_idle_run_keeps_it_running_when_you_return(self):
        self.to_countdown()
        self.run_for(301, step=1)
        self.assertEqual(self.phase(), "running")
        self.start_now()
        for _ in range(3):
            self.mac.type_key()
            self.run_for(1, step=1)
        self.assertEqual(self.phase(), "running")
        self.assertEqual(self.controller.loads, 1)

    def test_progress_is_reported_while_running(self):
        self.controller.left = 4000
        self.start_now()
        self.controller.left = 3940
        self.run_for(30 * 60, step=5)
        progress = self.scheduler.state["progress"]
        self.assertEqual((progress["done"], progress["this_run"], progress["percent"]), (398, 60, 9.2))
        self.assertAlmostEqual(progress["per_hour"], 120, delta=2)
        self.assertAlmostEqual(progress["hours_left"], 3940 / 120, delta=1)

    def test_segments_continue_without_idle_time(self):
        self.mac.type_key()
        self.start_now()
        self.controller.exit_code = 0
        self.run_for(2, step=1)
        self.assertEqual((self.phase(), self.controller.workers), ("running", 2))


class AppMemoryTests(unittest.TestCase):
    def test_helpers_count_toward_their_app_and_system_processes_are_left_out(self):
        rows = [(900_000, "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT"),
                (400_000, "/Applications/ChatGPT.app/Contents/Frameworks/Codex Framework.framework/Helpers/"
                          "Codex (Aperitif).app/Contents/MacOS/Codex (Aperitif) --type=gpu"),
                (700_000, "/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/"
                          "com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent"),
                (100_000, "/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari"),
                (7_000_000, "/Users/x/.lmstudio/extensions/backends/llama-server"),
                (90_000, "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder"),
                (100_000, "/Applications/LM Studio.app/Contents/MacOS/LM Studio")]
        self.assertEqual(scheduler.app_memory(rows), [{"name": "ChatGPT", "mb": 1270}, {"name": "Safari", "mb": 781}])


if __name__ == "__main__":
    unittest.main()
