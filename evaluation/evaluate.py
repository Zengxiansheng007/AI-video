"""Private, offline evaluator. Hashes evidence files without playback or model calls."""
import argparse
import json
import sys
from pathlib import Path

from blind import blind, freeze, verify
from grading import score
from history import replay
from regression import regression
from usage import summarize


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, report):
    data = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
    if path:
        with path.open("x", encoding="utf-8") as out:
            out.write(data)
    else:
        print(data)


def evaluate(args):
    if args.command == "history":
        return replay(args.source)
    if args.command == "regression":
        return regression(args.source, args.sha256, load(args.reviews))
    source = load(args.source)
    if args.command == "usage":
        return summarize(source)
    if args.command == "freeze":
        return freeze(source)
    if args.command == "request":
        return dict(request=verify(source)["request"])
    if args.command == "blind":
        packet, key = blind(source, load(args.answers))
        save(args.key, key)
        return packet
    if args.command == "score":
        packet = load(args.answers)
        before = score(source, packet, load(args.reviews))
        if not (args.reason or args.revision or args.rejudgments):
            return before
        if not (args.reason and args.reason.strip() and args.revision and args.rejudgments):
            raise ValueError("correction requires --revision, --reason and --rejudgments")
        after = score(source, packet, load(args.rejudgments), load(args.revision))
        return dict(reason=args.reason, before=before, after=after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("history", "usage", "freeze", "request", "blind", "score", "regression"):
        cmd = commands.add_parser(name)
        cmd.add_argument("source", type=Path)
        cmd.add_argument("--out", type=Path, help="new private JSON report")
        if name == "regression":
            cmd.add_argument("--sha256", required=True, help="pinned reference file SHA-256")
        if name in ("regression", "score"):
            cmd.add_argument("--reviews", type=Path, required=True)
        if name in ("blind", "score"):
            cmd.add_argument("--answers", type=Path, required=True)
        if name == "score":
            cmd.add_argument("--revision", type=Path)
            cmd.add_argument("--reason")
            cmd.add_argument("--rejudgments", type=Path)
        if name == "blind":
            cmd.add_argument("--key", type=Path, required=True)
    args = parser.parse_args()
    try:
        save(args.out, evaluate(args))
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
