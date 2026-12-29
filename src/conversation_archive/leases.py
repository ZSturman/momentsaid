"""Cooperative ownership of LM Studio models between local apps (Conversation Archive, BetterWorkspace).

Files in ~/Library/Application Support/LocalModelLeases/ (one JSON file per owner, rewritten atomically):

- holds/<owner>.json: "please do not load or use LM Studio models until this expires". The holder renews it
  every few seconds; a hold whose `expires` has passed (for example after a crash) is ignored.
- leases/<owner>.json: "this LM Studio instance is mine". Other apps must neither send requests to it, reuse
  it, nor unload it.
- acks/<owner>.json: written by an app that honors holds, naming the hold it is currently honoring and whether
  it has released its own models, so a holder knows when the other app has stepped back.

The protocol is deliberately file-based so that any process can take part without a running broker.
"""
from pathlib import Path
import json
import os
import time

ROOT = Path.home() / "Library/Application Support/LocalModelLeases"
HOLD_SECONDS = 120


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(data, indent=1))
    os.replace(temporary, path)


def _read_all(folder):
    output = []
    for path in sorted(folder.glob("*.json")):
        try:
            output.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return output


def hold(owner, reason, root=ROOT, seconds=HOLD_SECONDS, now=None):
    now = now or time.time()
    _write(root / "holds" / f"{owner}.json", {"owner": owner, "pid": os.getpid(), "reason": reason,
                                              "created": now, "expires": now + seconds})


def release_hold(owner, root=ROOT):
    (root / "holds" / f"{owner}.json").unlink(missing_ok=True)


def lease(owner, instance_id, model, root=ROOT, seconds=HOLD_SECONDS, now=None):
    now = now or time.time()
    _write(root / "leases" / f"{owner}.json", {"owner": owner, "pid": os.getpid(), "instance_id": instance_id,
                                               "model": model, "exclusive": True, "created": now,
                                               "expires": now + seconds})


def release_lease(owner, root=ROOT):
    (root / "leases" / f"{owner}.json").unlink(missing_ok=True)


def active(kind, root=ROOT, exclude=None, now=None):
    """Unexpired holds or leases, optionally excluding one owner."""
    now = now or time.time()
    return [item for item in _read_all(root / kind) if item.get("expires", 0) > now and item.get("owner") != exclude]


def acknowledgements(root=ROOT, now=None, max_age=60):
    now = now or time.time()
    return {item["owner"]: item for item in _read_all(root / "acks") if now - item.get("at", 0) <= max_age}


def acknowledge(owner, honoring, released, root=ROOT, now=None):
    _write(root / "acks" / f"{owner}.json", {"owner": owner, "pid": os.getpid(), "honoring": honoring,
                                             "released": released, "at": now or time.time()})
