#!/usr/bin/env python3
"""Prints only the named sections of docs/add-to-your-app.md, so an assistant never reads the whole guide.

Use: guide.py ai 2 4 5 7 | results | update | list
Numbers pick numbered sections. ai is For AI assistants, results is What you get back, update is Updating Reflex.
"""
import re
import sys
from pathlib import Path

GUIDE = Path(__file__).resolve().parents[1] / "docs/add-to-your-app.md"
NAMES = {"ai": "For AI assistants", "results": "What you get back", "update": "Updating Reflex"}
ALIASES = {title: alias for alias, title in NAMES.items()}


def sections():
    out, title, lines = {}, None, []
    for line in GUIDE.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            if title:
                out[title] = lines
            title, lines = line[3:].strip(), [line]
        elif title:
            lines.append(line)
    if title:
        out[title] = lines
    return out


def label(title):
    if title in ALIASES:
        return ALIASES[title]
    match = re.match(r"^(\d+)\.\s", title)
    return match.group(1) if match else title


def format_list(all_sections):
    rows = [(label(title), title) for title in all_sections]
    width = max((len(key) for key, _ in rows), default=0)
    return "\n".join(f"{key:<{width}}  {title}" for key, title in rows)


def find(all_sections, key):
    if key in NAMES:
        return NAMES[key] if NAMES[key] in all_sections else None
    if key in all_sections:
        return key
    lower = key.lower()
    for title in all_sections:
        if title.lower() == lower:
            return title
    for title in all_sections:
        if re.match(rf"{re.escape(key)}\.\s", title):
            return title
    return None


def main(keys):
    all_sections = sections()
    if keys in (["-h"], ["--help"]):
        print(__doc__.strip() + "\n\nSections:\n" + format_list(all_sections))
        return 0
    if not keys or keys == ["list"]:
        print(format_list(all_sections))
        return 0
    missing = [k for k in keys if not find(all_sections, k)]
    if missing:
        print(f"Unknown section {', '.join(missing)}. Sections:\n" + format_list(all_sections), file=sys.stderr)
        return 2
    for key in keys:
        print("\n".join(all_sections[find(all_sections, key)]).rstrip() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
