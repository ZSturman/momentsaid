"""Refuse private archive content in a commit. Runs from the pre-commit hook.

    python3 ops/hooks/check.py --all              every tracked file
    python3 ops/hooks/check.py --package dist/*   what the built packages contain
    python3 ops/hooks/check.py --history [REF]    every version of every file, and every commit, that REF would publish

Turn the hooks on once per clone:  git config core.hooksPath ops/hooks
Only file names, sizes and patterns are printed, never the private text that matched.
"""
from pathlib import Path
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile

SUPPORT = Path.home() / "Library/Application Support"
# The second folder belongs to the app's former name and is still used by archives made with it.
DATA = [Path(os.environ["CONVERSATION_ARCHIVE_DATA"])] if os.environ.get("CONVERSATION_ARCHIVE_DATA") else [
    SUPPORT / "Conversation Archive", SUPPORT / "Marco Polo Life Archive"]
# The project has no text, JSON or CSV files of its own, so any that appears is probably a transcript or an export.
MEDIA = re.compile(r"\.(mp4|mov|m4[av]|mp3|wav|aiff?|flac|aac|srt|vtt|txt|json|csv|sqlite\w*|sqlite-\w+|db|jsonl|zip|safetensors|npz|pem|key|p12|log)$", re.I)
PRIVATE = re.compile(r"(^|/)(private|Added|preserved|backups)/|(^|/)(participants\.json|\.env[^/]*)$")
PATTERNS = {
    "home folder path": re.compile(r"/Users/(?!you\b|name\b|example\b)[A-Za-z][\w.-]+"),
    "email address": re.compile(r"\b[\w.+-]+@(?!users\.noreply\.github\.com|example\.|anthropic\.com)[\w-]+\.(?:com|net|org|edu|io|me)\b"),
    "credential": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:hf_|ghp_|github_pat_|sk-)[A-Za-z0-9_-]{20,}|\bAKIA[0-9A-Z]{16}\b"),
}
AUTHOR = {"LICENSE", "pyproject.toml", "PKG-INFO"}  # These name the author, who may also be a participant.
LIMIT = 1_000_000
SCREENSHOT = re.compile(r"^docs/images/[\w-]+\.png$")  # Only pictures of the invented demo archive (examples/make_demo.py).


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def names():
    """Everything the participants are called: export labels such as "Alex R", first names and nicknames."""
    found = set()
    for folder in DATA:
        try:
            for person in json.loads((folder / "participants.json").read_text())["people"]:
                found |= {person["label"], person.get("name") or person["label"].split(" ")[0], *person.get("aliases", [])}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(name for name in found if len(name) > 2)


def problems(path, content, private_names):
    if MEDIA.search(path) or PRIVATE.search(path):
        yield "recording, transcript, database or private file"
        return
    if len(content) > LIMIT:
        yield f"larger than {LIMIT:,} bytes"
    if path == "uv.lock" or SCREENSHOT.match(path) and content.startswith(b"\x89PNG"):
        return
    try:
        text = content.decode()
    except UnicodeDecodeError:
        yield "not a text file"
        return
    for kind, pattern in PATTERNS.items():
        if match := pattern.search(text):
            yield f"{kind} on line {text.count(chr(10), 0, match.start()) + 1}"
    for name in () if path.split("/")[-1] in AUTHOR or path.startswith("commit ") else private_names:
        spelled = re.escape(name).replace(r"\ ", "[ _]")
        if match := re.search(rf"(?<![A-Za-z]){spelled}(?![A-Za-z])", text, re.I):
            yield f"a participant's name on line {text.count(chr(10), 0, match.start()) + 1}"


def packed(package):
    if package.endswith(".whl"):
        with zipfile.ZipFile(package) as archive:
            for name in archive.namelist():
                if ".dist-info/" not in name:
                    yield name, archive.read(name)
    else:
        with tarfile.open(package) as archive:
            for member in archive.getmembers():
                if member.isfile():
                    yield member.name, archive.extractfile(member).read()


def history(ref):
    """(path, content) for each file version reachable from `ref`, and one entry for each commit."""
    for commit in git("rev-list", ref).decode().split():
        yield f"commit {commit[:7]}", git("show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", commit)
    for line in git("rev-list", "--objects", ref).decode().splitlines():
        sha, _, path = line.partition(" ")
        if path and git("cat-file", "-t", sha).strip() == b"blob":
            yield path, git("cat-file", "blob", sha)


def main():
    if "--history" in sys.argv:
        files = list(history(next(iter(sys.argv[sys.argv.index("--history") + 1:]), "HEAD")))
        print(f"{len(files)} file versions and commits checked")
    elif "--package" in sys.argv:
        files = [file for package in sys.argv[sys.argv.index("--package") + 1:] for file in packed(package)]
        print(f"{len(files)} packed files checked")
    else:
        listing = ["ls-files", "-z"] if "--all" in sys.argv else ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"]
        files = ((path, git("show", f":{path}")) for path in filter(None, git(*listing).decode().split("\0")))
    private_names, found = names(), 0
    for path, content in files:
        for problem in problems(path, content, private_names):
            print(f"{path}: {problem}", file=sys.stderr)
            found += 1
    if found:
        print(f"\nRefused: {found} possible private item(s). Remove them, or commit with --no-verify if you are sure.", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
