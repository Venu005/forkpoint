import argparse
import json
from pathlib import Path

DEFAULT_PATH = Path("notes.json")


def load(path: Path) -> list[str]:
    return json.loads(path.read_text()) if path.exists() else []


def save(path: Path, notes: list[str]) -> None:
    path.write_text(json.dumps(notes))


def main(argv: list[str], path: Path = DEFAULT_PATH) -> str:
    """Run a command and return what it prints."""
    parser = argparse.ArgumentParser(prog="notes")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("text")
    commands.add_parser("list")
    commands.add_parser("stats")
    args = parser.parse_args(argv)

    notes = load(path)
    if args.command == "stats":
        counts = [len(note.split()) for note in notes]
        return f"notes: {len(notes)}, words: {sum(counts)}, longest: {max(counts, default=0)}"
    if args.command == "add":
        notes.append(args.text)
        save(path, notes)
        return f"added note {len(notes)}"
    return "\n".join(f"{i}. {note}" for i, note in enumerate(notes, 1))


if __name__ == "__main__":
    print(main(__import__("sys").argv[1:]))
