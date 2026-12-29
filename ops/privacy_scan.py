"""Look for private archive content in files that will be shared.

    uv run python ops/privacy_scan.py src tests docs README.md

Reports people, places and organizations named in the archive, home-folder paths, email addresses, and any six words in a
row that also occur in a transcript. Common names and phrases match too: read the output, do not count it.
The archive is only read. `private` folders, `.git` and `.venv` are skipped.
"""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import re

from conversation_archive.db import DATA, connect

SKIP = {"private", "__pycache__", ".venv", ".git"}
RUN = 6
try:
    EVERYDAY = {word.strip() for word in open("/usr/share/dict/words", encoding="utf-8") if word[:1].islower()}
except OSError:
    EVERYDAY = set()


def words(text):
    return re.findall(r"[a-z0-9']+", text.lower())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--db", type=Path, default=DATA / "archive.sqlite")
    args = parser.parse_args()
    db = connect(args.db)
    db.execute("PRAGMA query_only=1")
    names = {r["name"]: r["type"] for r in db.execute("SELECT name,type FROM entity") if len(r["name"]) > 2}
    from conversation_archive.participants import active
    names |= {name: "participant" for name in [*active().names, *active().names.values(), *active().aliases]}
    runs, checked = defaultdict(set), 0
    for root in args.paths:
        for file in [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file()):
            if SKIP & set(file.parts[len(root.parts):]):
                continue
            try:
                text = file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                print(f"BINARY  {file}")
                continue
            checked += 1
            found = [f"{n} ({kind})" for n, kind in names.items() if n in text and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text)]
            # In lower case too: a word list is as revealing as a sentence. Everyday words are left out.
            lowered = text.casefold()
            found += [f"{n.casefold()} (lower case, {kind})" for n, kind in names.items()
                      if n not in text and n.casefold() in lowered and (kind == "participant" or n.casefold() not in EVERYDAY)
                      and re.search(rf"(?<!\w){re.escape(n.casefold())}(?!\w)", lowered)]
            if found:
                print(f"NAME    {file}: {', '.join(sorted(found))}")
            for match in set(re.findall(r"/Users/[A-Za-z][\w.-]+|[\w.+-]+@[\w-]+\.[a-z]{2,}", text)):
                print(f"PERSON  {file}: {match}")
            tokens = words(text)
            for i in range(len(tokens) - RUN + 1):
                runs[tuple(tokens[i:i + RUN])].add(file.name)
    hits = Counter()
    for (text,) in db.execute("SELECT text FROM passage"):
        tokens = words(text)
        hits.update(run for i in range(len(tokens) - RUN + 1) if (run := tuple(tokens[i:i + RUN])) in runs)
    for run, count in sorted(hits.items(), key=lambda item: item[1]):
        print(f"PHRASE  {', '.join(sorted(runs[run]))}: \"{' '.join(run)}\" ({count} passages)")
    print(f"Checked {checked} files.")


if __name__ == "__main__":
    main()
