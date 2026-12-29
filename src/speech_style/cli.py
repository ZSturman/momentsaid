"""`speech-style`: measure recordings and transcripts from the terminal. Nothing is uploaded; sources are only read."""
from pathlib import Path
import argparse
import json
import sys

from .audio import MIN_PAUSE_SECONDS, PAUSE_THRESHOLD, analyze_audio, measure
from .style import FLAGS, LIMITATIONS, speaking_style
from .text import analyze_corpus, transcript_record
from .transcribe import transcribe_folder


def transcript_lines(path):
    """(lines, language) from a Whisper JSON or a plain transcript."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        try:
            document = json.loads(path.read_text(encoding="utf-8-sig"))
            return [segment["text"] for segment in document["segments"]], document.get("language")
        except (KeyError, TypeError) as error:
            raise ValueError("Expected a Whisper JSON transcript with a segments list") from error
    return path.read_text(encoding="utf-8-sig").splitlines(), None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="speech-style", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("transcript", "Count words, sentences and written fillers in one UTF-8 transcript"),
                       ("corpus", "Count every .txt transcript below a folder"),
                       ("audio", "Measure duration, loudness and quiet intervals"),
                       ("style", "Speaking style of one recording: measurements and transcript-based estimates"),
                       ("transcribe", "Write local Whisper transcripts for recordings that have none")):
        command = commands.add_parser(name, help=text)
        command.add_argument("input", type=Path)
        command.add_argument("--output", type=Path, help="Folder for transcripts (default: beside each recording)"
                             if name == "transcribe" else "Write the JSON report to a new file")
        if name in {"audio", "style"}:
            command.add_argument("--transcript", type=Path, required=name == "style",
                                 help="Matching transcript" + (" (Whisper .json, or text)" if name == "style" else ""))
            command.add_argument("--pause-threshold", type=float, default=PAUSE_THRESHOLD, metavar="DBFS")
            command.add_argument("--min-pause-length", type=float, default=MIN_PAUSE_SECONDS, metavar="SECONDS")
        if name == "audio":
            command.add_argument("--pitch", action="store_true", help="Also estimate voiced pitch (needs librosa)")
        if name == "transcribe":
            command.add_argument("--model", default="turbo", help="turbo, large-v3, or an MLX Whisper model")
            command.add_argument("--language", help="Whisper language code; omit to detect it")
            command.add_argument("--dry-run", action="store_true")
            command.add_argument("--force", action="store_true", help="Replace transcripts in --output")
    args = parser.parse_args(argv)
    try:
        if args.command == "transcript":
            report = {"schema_version": 1, **transcript_record(args.input)}
        elif args.command == "corpus":
            report = analyze_corpus(args.input)
        elif args.command == "audio":
            report = analyze_audio(args.input, args.transcript, args.pitch, args.pause_threshold, args.min_pause_length)
        elif args.command == "style":
            lines, language = transcript_lines(args.transcript)
            style = speaking_style(measure(args.input, args.pause_threshold, args.min_pause_length), lines, language=language)
            report = {"schema_version": 1, "recording": args.input.name, **style,
                      "flag_meanings": {flag: FLAGS[flag] for flag in style["flags"]}, "limitations": LIMITATIONS}
        else:
            report = transcribe_folder(args.input, output=args.output, model=args.model, language=args.language,
                                       force=args.force, dry_run=args.dry_run,
                                       progress=lambda text: print(text, file=sys.stderr))
        text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if args.output and args.command != "transcribe":
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as output:
                output.write(text)
            print(f"Report saved to {args.output}", file=sys.stderr)
        else:
            print(text, end="")
    except (OSError, ValueError, EOFError) as error:
        parser.exit(2, f"speech-style: {error}\n")
    if report.get("interrupted"):
        return 130
    return 1 if report.get("errors") or report.get("failures") else 0


if __name__ == "__main__":
    sys.exit(main())
