from contextlib import closing
from importlib.metadata import version
from pathlib import Path
import argparse
import json
import os
import sys
import time

from .db import DATA, connect, migrate, setting, status
from .ingest import ingest, register, verify_media


def announce(message):
    print(message, file=sys.stderr, flush=True)


def manifest_ids(path):
    items = json.loads(Path(path).read_text())
    if isinstance(items, dict):
        items = items.get("holdout") or items.get("recordings") or []
    if not isinstance(items, list) or not items:
        raise ValueError("Expected a nonempty JSON list of recording IDs or objects with recording_id")
    return [item if isinstance(item, str) else item["recording_id"] for item in items], items


START = """Conversation Archive: search your own recorded video messages on this Mac.

  conversation-archive make-demo ~/demo                 make invented recordings to try the app with
  conversation-archive process "/path/to/your/export" --no-model
                                                        import the folder, transcribe and index it
  conversation-archive serve --open                     open the app in your browser

Originals are only read. All commands: conversation-archive --help"""


def main():
    if len(sys.argv) == 1:
        print(START)
        return
    parser = argparse.ArgumentParser(prog="conversation-archive", description="Search a private video conversation archive")
    parser.add_argument("--version", action="version", version=f"conversation-archive {version('conversation-archive')}")
    parser.add_argument("--db", type=Path, default=DATA / "archive.sqlite")
    commands = parser.add_subparsers(dest="command", required=True)

    stats = commands.add_parser("status", help="Coverage of every processing stage")
    stats.add_argument("--recordings", action="store_true")
    commands.add_parser("extraction-status", help="Progress of model extraction by conversation")
    check = commands.add_parser("verify", help="Recheck the database against the original archive")
    check.add_argument("--mp4-sample", type=int, default=40, help="MP4 files to re-hash (0 skips)")
    check.add_argument("--output", type=Path, help="Also write the JSON report to this path")

    ingest_cmd = commands.add_parser("ingest", help="Index new or changed recordings (read-only on sources)")
    ingest_cmd.add_argument("root", type=Path)
    media = commands.add_parser("verify-media")
    media.add_argument("--limit", type=int)
    semantic = commands.add_parser("index-semantic")
    semantic.add_argument("--batch-size", type=int, default=192)
    rebuild = commands.add_parser("reindex")
    rebuild.add_argument("stage", choices=["text", "semantic"])
    rebuild.add_argument("--batch-size", type=int, default=192)
    commands.add_parser("tag", help="Archive-wide keyword topics and present-tense activity rules")
    llm = commands.add_parser("extract-llm", help="Structured extraction with a local LM Studio model")
    llm.add_argument("--model", default=None)
    llm.add_argument("--thread")
    llm.add_argument("--sender", help="Full sender label, such as 'Jordan M'")
    llm.add_argument("--ids", type=Path, help="JSON list of recording IDs")
    llm.add_argument("--start")
    llm.add_argument("--end")
    llm.add_argument("--limit", type=int)
    llm.add_argument("--workers", type=int, default=8)
    llm.add_argument("--hours", type=float, help="Stop submitting new chunks after this many hours")
    llm.add_argument("--order", choices=["spread", "chronological"], default="spread")
    llm.add_argument("--max-tokens", type=int, default=2600, help="Output token limit per chunk")
    llm.add_argument("--retry-tokens", type=int, default=8192, help="Limit for one retry of a truncated response")
    pilot = commands.add_parser("extract", aliases=["pilot"], help="Model extraction for a manifest of recordings")
    pilot.add_argument("manifest", type=Path, help="JSON file of recording IDs or objects with recording_id")
    redo = commands.add_parser("rederive", help="Re-validate cached model responses into a new revision")
    redo.add_argument("source")
    redo.add_argument("target")
    commands.add_parser("revalidate", help="Apply the latest validation rules to cached model responses")
    report = commands.add_parser("coverage-report", help="Write counts-only coverage markdown")
    report.add_argument("--output", type=Path)
    commands.add_parser("reconcile", help="Rebuild conflict relations between claims")
    commands.add_parser("link-replies")
    commands.add_parser("lexicon", help="Archive-wide animal and fine-grained subject tagging")
    themes = commands.add_parser("themes-llm", help="Model pass for story ideas, theories, deaths, emotional moments...")
    themes.add_argument("--model", default=None)
    themes.add_argument("--thread")
    themes.add_argument("--ids", type=Path, help="JSON list of recording IDs")
    themes.add_argument("--limit", type=int)
    themes.add_argument("--workers", type=int, default=8)
    themes.add_argument("--hours", type=float, help="Stop submitting new chunks after this many hours")
    themes.add_argument("--served-as", help="LM Studio instance identifier to send requests to")
    themes.add_argument("--guard", action="store_true",
                        help="Pause (exit 75) when another model is loaded or macOS memory pressure rises")
    themes.add_argument("--tolerate-warning", action="store_true",
                        help="With --guard, pause only at critical memory pressure (runs you started yourself)")
    commands.add_parser("themes-status", help="Progress of the themes model pass")
    sched = commands.add_parser("scheduler", help="Idle-time scheduler for the themes pass")
    sched.add_argument("action", choices=["run", "status", "enable", "disable", "pause", "resume", "start-now",
                                          "cancel", "not-yet", "skip-session", "set"])
    sched.add_argument("--minutes", type=float, help="not-yet: minutes before checking again")
    sched.add_argument("--idle-minutes", type=float)
    sched.add_argument("--countdown-minutes", type=float)
    commands.add_parser("group-themes", help="Recompute groups of items that describe the same idea or event")
    fix = commands.add_parser("correct-item", help="Correct a theme item")
    fix.add_argument("item_key")
    fix.add_argument("action", choices=["reject", "restore", "retitle", "move", "rename_group", "retype"])
    fix.add_argument("--reason", required=True)
    fix.add_argument("--updated", type=json.loads, help='JSON, e.g. \'{"title":"..."}\' or \'{"to":"ITEM_KEY"}\'')
    process = commands.add_parser("process", help="Transcribe and index new or changed recordings, then refresh every stage")
    process.add_argument("root", type=Path, nargs="?", metavar="FOLDER", help="Your recordings; needed only the first time")
    process.add_argument("--no-transcribe", action="store_true")
    process.add_argument("--no-model", action="store_true", help="Skip local-model stages (extraction, themes, reconcile)")
    process.add_argument("--job", help="Job id to report progress to (used by the explorer)")
    process.add_argument("--speaking", action="store_true", help="Also measure speaking style for recordings not measured yet")
    speaking = commands.add_parser("speaking-style", help="Measure pauses and loudness, and estimate pace (optional, no model)")
    speaking.add_argument("--limit", type=int)
    speaking.add_argument("--workers", type=int, default=6)
    summary = commands.add_parser("speaking-summary", help="Typical speaking style per person and year")
    summary.add_argument("--speaker")
    summary.add_argument("--thread")
    summary.add_argument("--start")
    summary.add_argument("--end")
    who = commands.add_parser("participants", help="Show who is in the archive and who 'I' is")
    who.add_argument("--save", action="store_true", help="Write participants.json next to the database for editing")
    who.add_argument("--owner", help="With --save: the owner's sender label, such as 'Alex R'")
    commands.add_parser("scan", help="List new, changed and untranscribed source files without changing anything")
    transcribe = commands.add_parser("transcribe", help="Write Whisper transcripts next to videos that have none")
    transcribe.add_argument("--model", default="turbo", help="turbo, large-v3, or an MLX Whisper model")
    transcribe.add_argument("--limit", type=int)
    transcribe.add_argument("--language", help="Whisper language code; omit to detect it")

    query = commands.add_parser("query")
    query.add_argument("question")
    query.add_argument("--speaker")
    query.add_argument("--thread")
    query.add_argument("--start")
    query.add_argument("--end")
    query.add_argument("--axis", choices=["recording", "event", "knowledge"])
    query.add_argument("--exact", action="store_true")
    query.add_argument("--synthesize", action="store_true")
    query.add_argument("--limit", type=int, default=12)
    query.add_argument("--explain", action="store_true", help="Include the parsed plan, candidates, and coverage")
    query.add_argument("--brief", action="store_true", help="Print only the answer, status, and top evidence")
    analytics = commands.add_parser("analytics")
    analytics.add_argument("--thread")
    analytics.add_argument("--speaker")
    analytics.add_argument("--start")
    analytics.add_argument("--end")
    evidence = commands.add_parser("recording")
    evidence.add_argument("recording_id")

    edit = commands.add_parser("correct", help="Correct an extracted claim")
    edit.add_argument("claim_id")
    edit.add_argument("action", choices=["reject", "restore", "revise", "duplicate"])
    edit.add_argument("--reason", required=True)
    edit.add_argument("--updated", type=json.loads,
                      help='JSON fields, e.g. \'{"earliest":"2021-01-01","latest":"2022-01-01"}\' or \'{"duplicate_of":"ID"}\'')
    topic = commands.add_parser("correct-topic", help="Add or remove a topic for a recording")
    topic.add_argument("recording_id")
    topic.add_argument("topic")
    topic.add_argument("action", choices=["add", "remove"])
    topic.add_argument("--reason", required=True)
    words = commands.add_parser("correct-transcript", help="Record corrected text for a transcript segment")
    words.add_argument("segment_id", type=int)
    words.add_argument("text")
    words.add_argument("--reason", required=True)
    past = commands.add_parser("history", help="Correction history for a claim")
    past.add_argument("claim_id")
    review = commands.add_parser("review-reply")
    review.add_argument("later")
    review.add_argument("earlier")
    review.add_argument("status", choices=["confirmed", "rejected", "inferred"])
    review.add_argument("--reason", required=True)
    exclude = commands.add_parser("exclude")
    exclude.add_argument("kind", choices=["recording", "speaker", "person", "topic"])
    exclude.add_argument("value")
    exclude.add_argument("--restore", action="store_true")

    evaluation = commands.add_parser("evaluate", help="Run functional query cases")
    evaluation.add_argument("cases", type=Path)
    labels = commands.add_parser("evaluate-labels", help="Score extraction against reviewed labels")
    labels.add_argument("labels", type=Path)
    make = commands.add_parser("make-demo", help="Make a folder of invented recordings to try the app with")
    make.add_argument("folder", type=Path)
    demo = commands.add_parser("demo", help="Run example questions against your archive and write a report")
    demo.add_argument("--output", type=Path)
    export = commands.add_parser("export")
    export.add_argument("destination", type=Path)
    clean = commands.add_parser("purge-derived")
    clean.add_argument("stage", choices=["semantic", "relations"])
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8767)
    serve.add_argument("--open", action="store_true", help="Open the page in your browser")
    args = parser.parse_args()
    try:
        if args.command == "make-demo":
            from .make_demo import make_demo
            print(make_demo(args.folder))
            return
        migrate(args.db)
        if args.command == "scheduler":
            from . import scheduler
            if args.action == "run":
                scheduler.main(args.db.expanduser().resolve())
                return
            if args.action != "status":
                fields = {"minutes": args.minutes} if args.action == "not-yet" else {}
                if args.action == "set":
                    fields = {k: v for k, v in (("idle_minutes", args.idle_minutes),
                                                ("countdown_minutes", args.countdown_minutes)) if v is not None}
                scheduler.send_command(args.action.replace("-", "_"), **fields)
                time.sleep(6)  # The scheduler reads commands every few seconds.
            state = scheduler.status()
            print(json.dumps({k: state.get(k) for k in ("running", "phase", "reason", "remaining", "total",
                                                        "idle_seconds", "last_run", "config", "last_check")},
                             indent=2, default=str))
            return
        if args.command == "serve":
            from .server import serve
            serve(args.db, args.port, args.open)
            return
        with closing(connect(args.db)) as db:
            result = run(db, args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except RuntimeError as error:
        from .themes import YieldMachine
        if not isinstance(error, YieldMachine):
            raise
        print(f"conversation-archive: {error}", file=sys.stderr, flush=True)
        os._exit(75)  # EX_TEMPFAIL. Do not wait for requests still in flight; their chunks were not recorded.
    except KeyboardInterrupt:
        parser.exit(130, "conversation-archive: stopped. Finished work is saved; run the same command again to continue.\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"conversation-archive: {error}\n")


def run(db, args):
    command = args.command
    if command == "ingest":
        return ingest(db, args.root, announce)
    if command == "verify":
        from .verify import verify
        result = verify(db, mp4_sample=args.mp4_sample, announce=announce)
        if args.output:
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    if command == "tag":
        from .topics import run_rules
        return run_rules(db, announce)
    if command in {"extract-llm", "extract", "pilot"}:
        from .extract import DEFAULT_MODEL, run as extract
        if command == "extract-llm":
            if args.workers <= 0:
                raise ValueError("Workers must be positive")
            return extract(db, announce, model=args.model or DEFAULT_MODEL, workers=args.workers, thread=args.thread,
                           sender=args.sender, start=args.start, end=args.end, limit=args.limit, order=args.order,
                           ids=manifest_ids(args.ids)[0] if args.ids else None,
                           max_tokens=args.max_tokens, retry_tokens=args.retry_tokens,
                           deadline=time.time() + args.hours * 3600 if args.hours else None)
        ids, items = manifest_ids(args.manifest)
        with db:
            for item in items:
                rid = item if isinstance(item, str) else item["recording_id"]
                cohort = "pilot" if isinstance(item, str) else item.get("cohort", "pilot")
                db.execute("INSERT OR REPLACE INTO review_set VALUES('pilot',?,?)", (rid, cohort))
        return extract(db, announce, model=DEFAULT_MODEL, ids=ids, order="chronological")
    if command == "extraction-status":
        from .extract import progress
        return progress(db)
    if command == "coverage-report":
        from .report import coverage_report
        text = coverage_report(db)
        if args.output:
            args.output.write_text(text)
        return {"written": str(args.output) if args.output else None, "lines": text.count("\n")}
    if command == "revalidate":
        from .extract import revalidate
        return revalidate(db, announce)
    if command == "rederive":
        from .extract import rederive
        return rederive(db, announce, args.source, args.target)
    if command == "reconcile":
        from .knowledge import reconcile
        return reconcile(db)
    if command == "link-replies":
        from .threads import analyze_replies
        return analyze_replies(db, announce)
    if command == "lexicon":
        from .lexicon import run_lexicon
        return run_lexicon(db, announce)
    if command == "themes-llm":
        from .extract import DEFAULT_MODEL
        from .themes import group_items, run as run_themes
        import fcntl
        import signal
        from .themes import STOP_REQUESTED
        lock = open(args.db.expanduser().resolve().parent / "themes-llm.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Released by the OS when the process ends.
        except OSError:
            raise ValueError("Another themes run is already in progress") from None
        signal.signal(signal.SIGTERM, lambda *_: STOP_REQUESTED.set())
        result = run_themes(db, announce, model=args.model or DEFAULT_MODEL, workers=args.workers, thread=args.thread,
                            ids=manifest_ids(args.ids)[0] if args.ids else None, limit=args.limit,
                            deadline=time.time() + args.hours * 3600 if args.hours else None, guard=args.guard,
                            served_as=args.served_as, tolerate_warning=args.tolerate_warning)
        result["groups"] = group_items(db, announce)
        return result
    if command == "themes-status":
        from .themes import progress as themes_progress
        return themes_progress(db)
    if command == "group-themes":
        from .themes import group_items
        return group_items(db, announce)
    if command == "correct-item":
        from .themes import correct as correct_item
        return {"theme_correction_id": correct_item(db, args.item_key, args.action, args.reason, args.updated)}
    if command == "participants":
        from .participants import active, describe, save
        path = str(save(db, args.owner)) if args.save else None
        return {**describe(active()), **({"saved": path} if path else {})}
    if command == "scan":
        from .pipeline import scan
        return scan(db)
    if command == "transcribe":
        from .pipeline import transcribe_missing
        from speech_style.transcribe import model_id
        return transcribe_missing(db, announce, model=model_id(args.model), limit=args.limit, language=args.language)
    if command == "speaking-style":
        from .speaking import run as measure_speaking
        return measure_speaking(db, announce, limit=args.limit, workers=args.workers)
    if command == "speaking-summary":
        from .speaking import summary
        return summary(db, {"speaker": args.speaker, "thread": args.thread, "start": args.start, "end": args.end})
    if command == "process":
        from .pipeline import process
        if args.root:
            register(db, args.root)
        return process(db, args.db.expanduser().resolve(), announce, transcribe=not args.no_transcribe,
                       use_model=not args.no_model, speaking=args.speaking, job=args.job)
    if command == "analytics":
        from .knowledge import analytics
        from .query import make_plan, retrieval_coverage
        plan = make_plan("", speaker=args.speaker, thread=args.thread, start=args.start, end=args.end)
        return {"coverage": retrieval_coverage(db, plan), "metrics": analytics(db, plan)}
    if command == "review-reply":
        from .threads import review_reply
        return {"review_id": review_reply(db, args.later, args.earlier, args.status, args.reason)}
    if command == "correct":
        from .knowledge import correct
        return {"correction_id": correct(db, args.claim_id, args.action, args.reason, args.updated)}
    if command == "correct-topic":
        from .knowledge import correct_topic
        return {"topic_correction_id": correct_topic(db, args.recording_id, args.topic, args.action, args.reason)}
    if command == "correct-transcript":
        from .knowledge import correct_transcript
        return {"transcript_correction_id": correct_transcript(db, args.segment_id, args.text, args.reason)}
    if command == "history":
        from .knowledge import history
        return {"claim_id": args.claim_id, "corrections": history(db, args.claim_id)}
    if command == "exclude":
        from .maintenance import set_exclusion
        return set_exclusion(db, args.kind, args.value, args.restore)
    if command == "recording":
        from .server import recording_detail
        result = recording_detail(db, args.recording_id)
        if not result:
            raise ValueError("Recording unavailable")
        return result
    if command == "evaluate":
        from .evaluate import evaluate
        return evaluate(db, json.loads(args.cases.read_text()))
    if command == "evaluate-labels":
        from .evaluate import score_labels
        return score_labels(db, json.loads(args.labels.read_text()))
    if command == "demo":
        from .evaluate import demonstration
        result = demonstration(db)
        if args.output:
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    if command == "export":
        from .maintenance import export_db
        return export_db(db, args.destination)
    if command == "purge-derived":
        from .maintenance import purge_derived
        return purge_derived(db, args.stage)
    if command == "reindex" and args.stage == "text":
        with db:
            db.execute("INSERT INTO passage_fts(passage_fts) VALUES('rebuild')")
            db.execute("INSERT INTO claim_fts(claim_fts) VALUES('rebuild')")
        return {"passages_indexed": db.execute("SELECT count(*) FROM passage").fetchone()[0],
                "claims_indexed": db.execute("SELECT count(*) FROM claim").fetchone()[0]}
    if command in {"index-semantic", "reindex"}:
        from .semantic import build_index, model_directory
        if args.batch_size <= 0:
            raise ValueError("Batch size must be positive")
        return build_index(db, model_directory(db, args.db.expanduser().resolve().parent), announce,
                           batch_size=args.batch_size)
    if command == "query":
        from .query import answer, make_plan
        plan = make_plan(args.question, speaker=args.speaker, thread=args.thread, start=args.start, end=args.end,
                         exact=args.exact, axis=args.axis)
        result = answer(db, plan, limit=max(1, min(args.limit, 50)), synthesize=args.synthesize)
        if args.brief:
            structured = result.get("structured") or {}
            top = (structured.get("evidence") or result["evidence"])[:5]
            return {"answer": result["answer"], "status": result["status"], "confidence": result["confidence"],
                    "intent": result["plan"]["intent"], "coverage": result["explanation"]["coverage"]["scope"],
                    "evidence": [{k: item.get(k) for k in ("date", "speaker", "quote", "start_ms", "temporal_label",
                                                         "recording_id", "claim_id")} for item in top]}
        if not args.explain:
            result.pop("diagnostics", None)
            result.pop("explanation", None)
        return result
    if command == "verify-media":
        root = setting(db, "source_root")
        if not root:
            raise ValueError('No recordings have been added yet. In Terminal, run: conversation-archive process "/path/to/your/folder" --no-model')
        return verify_media(db, Path(root), announce, limit=args.limit)
    result = status(db)
    if getattr(args, "recordings", False):
        from .db import recording_stages
        result["by_recording"] = recording_stages(db)
    return result


if __name__ == "__main__":
    main()
