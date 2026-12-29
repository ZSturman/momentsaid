from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import errno
import json
import re
import sys
import traceback
import webbrowser

from .db import connect, recording_stages, setting, status
from .query import answer, make_plan, scope

STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/explore.js": ("explore.js", "text/javascript"), "/styles.css": ("styles.css", "text/css")}
PERSON = re.compile(r"/api/person/([^/]{1,180})")
PUBLIC_RECORDING = """
    SELECT r.id,r.thread,r.sender,r.stamp_local,r.zone,r.stamp_basis,r.duration_ms,r.flags,a.path
    FROM recording r LEFT JOIN asset a ON a.recording_id=r.id AND a.kind='video'
"""


def recording_detail(db, rid):
    from .knowledge import record_claims
    from .speaking import detail as speaking_detail
    from .threads import list_replies

    where, args = scope(make_plan(""))
    row = db.execute(PUBLIC_RECORDING + f" WHERE {where} AND r.id=?", (*args, rid)).fetchone()
    if not row:
        return None
    segments = db.execute("""
        SELECT s.id,s.start_ms,s.end_ms,s.text,
          (SELECT text FROM transcript_correction k WHERE k.segment_id=s.id ORDER BY k.id DESC LIMIT 1) AS corrected
        FROM segment s JOIN recording r ON r.active_version=s.version
        WHERE r.id=? AND trim(s.text)<>'' ORDER BY s.ordinal LIMIT 3000
    """, (rid,)).fetchall()
    topics = db.execute("""
        SELECT topic,count(*) AS mentions,group_concat(DISTINCT method) AS methods FROM active_topic_mention
        WHERE recording_id=? GROUP BY topic ORDER BY mentions DESC
    """, (rid,)).fetchall()
    items = db.execute("""SELECT i.item_key,i.type,i.title,i.summary,i.start_ms,i.quote,g.group_key FROM active_theme_item i
        LEFT JOIN theme_group_member g ON g.item_key=i.item_key WHERE i.recording_id=? ORDER BY i.start_ms""", (rid,)).fetchall()
    mentions = db.execute("""SELECT facet,value,family,count(*) AS mentions,min(start_ms) AS start_ms
        FROM active_subject_mention WHERE recording_id=? GROUP BY facet,value ORDER BY facet,mentions DESC""", (rid,)).fetchall()
    return {**dict(row), "segments": list(map(dict, segments)), "replies": list_replies(db, rid),
            "claims": record_claims(db, rid), "topics": list(map(dict, topics)),
            "speaking": speaking_detail(db, rid), "themes": list(map(dict, items)), "mentions": list(map(dict, mentions)),
            "processing": recording_stages(db, rid)[0]["stages"]}


def requested_range(header, size):
    if header is None:
        return 0, size - 1, False
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or size <= 0:
        raise ValueError("Invalid media range")
    left, right = match.groups()
    if not left and not right:
        raise ValueError("Empty media range")
    if not left:
        count = int(right)
        if count <= 0:
            raise ValueError("Invalid suffix media range")
        return max(0, size - count), size - 1, True
    first = int(left)
    last = min(size - 1, int(right)) if right else size - 1
    if first > last:
        raise ValueError("Media range outside file")
    return first, last, True


def apply_correction(db, body):
    from .knowledge import correct, correct_topic, correct_transcript
    from .threads import review_reply

    kind = body.get("type")
    reason = str(body.get("reason", ""))
    if kind == "claim":
        return {"correction_id": correct(db, str(body["claim_id"]), str(body["action"]), reason, body.get("updated"))}
    if kind == "topic":
        return {"topic_correction_id": correct_topic(db, str(body["recording_id"]), str(body["topic"]),
                                                     str(body["action"]), reason)}
    if kind == "transcript":
        return {"transcript_correction_id": correct_transcript(db, int(body["segment_id"]), str(body["text"]), reason)}
    if kind == "reply":
        return {"review_id": review_reply(db, str(body["later_id"]), str(body["earlier_id"]), str(body["status"]), reason)}
    if kind == "item":
        from .themes import correct as correct_item
        return {"theme_correction_id": correct_item(db, str(body["item_key"]), str(body["action"]), reason,
                                                    body.get("updated"))}
    raise ValueError("Unknown correction type")


def vocabulary(db):
    from .evaluate import example_questions
    from .lexicon import SUBJECTS
    from .participants import describe, senders
    from .pipeline import home_zone
    from .themes import AREAS, EMOTIONS, TYPES
    from .topics import TAXONOMY
    return {"topics": [{"id": k, "label": v[0], "family": v[1]} for k, v in TAXONOMY.items() if k != "other"],
            "subjects": [{"id": k, "label": v[0], "area": v[1]} for k, v in SUBJECTS.items()],
            "types": [{"id": k, "label": v[0], "description": v[1]} for k, v in TYPES.items()],
            "areas": AREAS, "emotions": [e for e in EMOTIONS if e != "none"],
            "animals": [dict(r) for r in db.execute("""SELECT value,family,count(DISTINCT recording_id) AS recordings
                FROM active_subject_mention WHERE facet='animal' GROUP BY value ORDER BY recordings DESC""")],
            "threads": [r[0] for r in db.execute("SELECT DISTINCT thread FROM recording WHERE present=1 ORDER BY 1")],
            "speakers": senders(db), "participants": describe(), "time_zone": home_zone(db), "examples": example_questions(db),
            "kinds": [r[0] for r in db.execute("SELECT DISTINCT kind FROM active_claim ORDER BY 1")]}


def library(db):
    from .db import coverage
    from .pipeline import jobs, scan
    from .themes import progress
    from .extract import progress as extraction_progress
    return {"scan": scan(db), "jobs": jobs(db), "coverage": coverage(db), "themes": progress(db),
            "extraction": extraction_progress(db),
            "lexicon": db.execute("""SELECT count(*) FROM stage WHERE name='lexicon' AND status='complete'
                AND revision=(SELECT value FROM settings WHERE key='lexicon_revision')""").fetchone()[0]}


def serve(db_path, port, open_page=False):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Requests can contain private search text.
            pass

        def deliver(self, payload, content_type, code=HTTPStatus.OK):
            self.send_response(code)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; media-src 'self'; object-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def json(self, data, code=HTTPStatus.OK):
            self.deliver(json.dumps(data, ensure_ascii=False).encode(), "application/json", code)

        def unexpected(self, error):
            """Answer instead of dropping the connection. Only the error's type and code location are printed:
            messages and queries can hold private text."""
            frame = traceback.extract_tb(error.__traceback__)[-1]
            print(f"{urlsplit(self.path).path}: {type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}",
                  file=sys.stderr, flush=True)
            self.json({"error": f"This page could not be loaded ({type(error).__name__}). Details are in the server output."},
                      HTTPStatus.INTERNAL_SERVER_ERROR)

        def local(self):
            if self.headers.get("Host") not in allowed_hosts:
                self.json({"error": "Use the local archive address"}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def media(self, db, rid):
            where, args = scope(make_plan(""))
            row = db.execute(PUBLIC_RECORDING + f" WHERE {where} AND r.id=?", (*args, rid)).fetchone()
            if not row or not row["path"]:
                self.json({"error": "Video is unavailable"}, HTTPStatus.NOT_FOUND)
                return
            root = Path(setting(db, "source_root")).resolve()
            video = (root / row["path"]).resolve()
            if not video.is_relative_to(root) or not video.is_file():
                self.json({"error": "Original video is unavailable"}, HTTPStatus.NOT_FOUND)
                return
            with video.open("rb") as stream:
                stream.seek(0, 2)
                size = stream.tell()
                try:
                    start, end, partial = requested_range(self.headers.get("Range"), size)
                except ValueError:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(end - start + 1))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if self.command == "HEAD":
                    return
                stream.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = stream.read(min(remaining, 256 * 1024))
                    if not chunk:
                        return
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def do_HEAD(self):
            self.do_GET()

        def do_POST(self):
            if not self.local():
                return
            origin = self.headers.get("Origin")
            # Browsers send Origin on cross-site POSTs; the custom header forces a CORS preflight we never grant.
            if (origin and urlsplit(origin).netloc not in allowed_hosts) or self.headers.get("X-Archive-Request") != "1":
                self.json({"error": "Corrections must come from the local archive page"}, HTTPStatus.FORBIDDEN)
                return
            url = urlsplit(self.path)
            params = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/upload":
                try:
                    from .pipeline import save_upload
                    length = int(self.headers.get("Content-Length", "0"))
                    with closing(connect(db_path)) as db:
                        path = save_upload(db, self.rfile, length, filename=params.get("filename", ""),
                                           thread=params.get("thread", ""), sender=params.get("sender", ""),
                                           recorded=params.get("recorded", ""))
                    self.json({"saved": path})
                except FileExistsError as error:
                    self.json({"error": str(error)}, HTTPStatus.CONFLICT)
                except (OSError, ValueError) as error:
                    self.json({"error": str(error) or "Upload failed"}, HTTPStatus.BAD_REQUEST)
                return
            if url.path not in {"/api/correct", "/api/process", "/api/dossier", "/api/portrait", "/api/scheduler"}:
                self.json({"error": "Page not found"}, HTTPStatus.NOT_FOUND)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 20_000 or "application/json" not in (self.headers.get("Content-Type") or ""):
                    raise ValueError("Send a JSON request under 20 KB")
                body = json.loads(self.rfile.read(length))
                with closing(connect(db_path)) as db:
                    if url.path == "/api/correct":
                        self.json(apply_correction(db, body))
                    elif url.path == "/api/process":
                        from .pipeline import start_job
                        self.json({"job": start_job(db, db_path, {"transcribe": bool(body.get("transcribe", True)),
                                                                  "model": bool(body.get("model", True)),
                                                                  "speaking": bool(body.get("speaking"))})})
                    elif url.path == "/api/scheduler":
                        from . import scheduler
                        action = str(body.get("action", ""))
                        allowed = {"enable", "disable", "pause", "resume", "start_now", "not_yet", "skip_session", "set", "cancel",
                                   "unload_foreign"}
                        if action not in allowed:
                            raise ValueError("Unknown scheduler action")
                        fields = {k: body[k] for k in ("minutes", "idle_minutes", "countdown_minutes",
                                                       "require_ac_power", "prompt", "instances") if k in body}
                        data = Path(db_path).expanduser().resolve().parent  # Never another archive's scheduler.
                        if not scheduler.status(data)["installed"]:
                            raise ValueError("Automatic processing is not set up for this archive")
                        scheduler.send_command(action, data, **fields)
                        self.json({"sent": action})
                    elif url.path == "/api/dossier":
                        from .catalog import group_dossier
                        result = group_dossier(db, str(body["key"]), refresh=bool(body.get("refresh")))
                        self.json(result or {"error": "Unknown group"}, HTTPStatus.OK if result else HTTPStatus.NOT_FOUND)
                    else:
                        from .catalog import person_portrait
                        year = body.get("year")
                        self.json(person_portrait(db, str(body["name"]), int(year) if year else None,
                                                  refresh=bool(body.get("refresh"))))
            except (KeyError, TypeError, ValueError) as error:
                self.json({"error": str(error) or "Invalid request"}, HTTPStatus.BAD_REQUEST)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as error:
                self.unexpected(error)

        def do_GET(self):
            if not self.local():
                return
            url = urlsplit(self.path)
            params = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path in STATIC:
                    file, mime = STATIC[url.path]
                    self.deliver(files("conversation_archive").joinpath("web", file).read_bytes(), mime)
                    return
                with closing(connect(db_path)) as db:
                    if url.path == "/api/status":
                        from .extract import progress
                        self.json({**status(db), "extraction_progress": progress(db)})
                    elif url.path == "/api/topics":
                        from .topics import TAXONOMY
                        self.json([{"id": k, "label": v[0], "family": v[1]} for k, v in TAXONOMY.items()])
                    elif url.path == "/api/search":
                        text = params.get("q", "")[:1000]
                        plan = make_plan(text, speaker=params.get("speaker"), thread=params.get("thread"),
                                         start=params.get("start"), end=params.get("end"),
                                         exact=params.get("mode") == "phrase", axis=params.get("axis") or None)
                        self.json(answer(db, plan, limit=14, synthesize=params.get("synthesize") == "1"))
                    elif url.path == "/api/analytics":
                        from .knowledge import analytics
                        from .query import retrieval_coverage
                        plan = make_plan("", speaker=params.get("speaker"), thread=params.get("thread"),
                                         start=params.get("start"), end=params.get("end"))
                        self.json({"coverage": retrieval_coverage(db, plan), "metrics": analytics(db, plan)})
                    elif url.path == "/api/speaking":
                        from .speaking import summary
                        self.json(summary(db, params))
                    elif url.path == "/api/recurring":
                        from .longitudinal import recurring_interests
                        plan = make_plan("", speaker=params.get("speaker"), thread=params.get("thread"))
                        self.json(recurring_interests(db, plan))
                    elif url.path == "/api/vocabulary":
                        self.json(vocabulary(db))
                    elif url.path == "/api/explore":
                        from .explore import explore
                        self.json(explore(db, params))
                    elif url.path == "/api/explore.csv":
                        from .explore import export_csv
                        payload = export_csv(db, params).encode()
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/csv; charset=utf-8")
                        self.send_header("Content-Disposition", 'attachment; filename="archive-explore.csv"')
                        self.send_header("Content-Length", str(len(payload)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(payload)
                    elif url.path == "/api/chronicle":
                        from .explore import chronicle
                        self.json(chronicle(db, params))
                    elif url.path == "/api/collections":
                        from .catalog import overview
                        self.json(overview(db))
                    elif url.path == "/api/collections/groups":
                        from .catalog import groups
                        self.json(groups(db, params))
                    elif match := re.fullmatch(r"/api/collections/group/([a-f0-9]{24})", url.path):
                        from .catalog import group_detail
                        detail = group_detail(db, match[1])
                        self.json(detail or {"error": "Unknown group"}, HTTPStatus.OK if detail else HTTPStatus.NOT_FOUND)
                    elif url.path == "/api/animals":
                        from .catalog import animals
                        self.json(animals(db, params))
                    elif url.path == "/api/subjects":
                        from .catalog import subjects
                        self.json(subjects(db, params))
                    elif url.path == "/api/people":
                        from .people import people_index
                        self.json(people_index(db))
                    elif match := PERSON.fullmatch(url.path):
                        from .people import person_profile
                        from urllib.parse import unquote
                        name = unquote(match[1])
                        if not re.fullmatch(r"[^\W\d_][\w .'-]{0,59}", name):
                            raise ValueError("Unknown person")
                        self.json(person_profile(db, name))
                    elif url.path == "/api/scheduler":
                        from . import scheduler
                        self.json(scheduler.status(Path(db_path).expanduser().resolve().parent))
                    elif url.path == "/api/library":
                        self.json(library(db))
                    elif match := re.fullmatch(r"/api/recording/([a-f0-9]{24})", url.path):
                        detail = recording_detail(db, match[1])
                        self.json(detail or {"error": "Recording unavailable"},
                                  HTTPStatus.OK if detail else HTTPStatus.NOT_FOUND)
                    elif match := re.fullmatch(r"/api/claim/([a-f0-9]{24})/history", url.path):
                        from .knowledge import history
                        self.json({"corrections": history(db, match[1])})
                    elif match := re.fullmatch(r"/media/([a-f0-9]{24})", url.path):
                        self.media(db, match[1])
                    else:
                        self.json({"error": "Page not found"}, HTTPStatus.NOT_FOUND)
            except (BrokenPipeError, ConnectionResetError):
                return
            except ValueError as error:
                self.json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except Exception as error:
                self.unexpected(error)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        raise ValueError(f"Port {port} is in use. The app may already be running at http://127.0.0.1:{port}. "
                         f"Otherwise choose another port: conversation-archive serve --port {port + 1}") from None
    with server:
        address = f"http://127.0.0.1:{server.server_port}"
        print(f"Conversation Archive · {address} · Ctrl-C stops it", flush=True)
        if open_page:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
