#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Remove a column label of the kit from an issue or PR.

Skills call this instead of 'gh api -X DELETE', which command guards often block as a whole. Only the
labels below can be removed: risk stages, incidents and review marks stay out of reach.

Usage:
  labels.py remove N LABEL...

Exit codes:
  0  the labels are gone, also if they were not set
  1  GitHub refused or is not readable
  2  unknown label or wrong call
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fabrik_lib as lib  # noqa: E402

REMOVABLE = ("Idee", "Konzept", "Stapel", "In Arbeit", "nachts", lib.LABEL_WAITING)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Spalten-Label von Issue oder PR entfernen")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("remove", help="Entfernt Labels, nicht gesetzte sind kein Fehler")
    p.add_argument("number", type=int, metavar="N")
    p.add_argument("labels", nargs="+", choices=REMOVABLE, metavar="LABEL", help=", ".join(REMOVABLE))
    args = parser.parse_args(argv)
    try:
        lib.change_labels(args.number, remove=args.labels, cwd=lib.repo_root())
    except lib.FabrikError as exc:
        print(f"Labels: {exc}", file=sys.stderr)
        return 1
    print(f"Entfernt von #{args.number}: {', '.join(args.labels)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
