#!/usr/bin/env python3
"""Layer-1 entry point, kept at the repo root because the challenge brief names it.

    python wechat_bridge.py --group "Elite20" --days 7 --output messages.jsonl

It is a thin wrapper around ``python -m wcm.cli bridge`` so the documented command and
the real implementation cannot drift apart.  Run ``python wechat_bridge.py --help`` for
all flags.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wcm.cli import main as cli_main  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        print("flags: --group <name> --days <n> --output <path> --source jsonl|chatlog|wechat-cli")
        return 0
    return cli_main(["bridge", *argv])


if __name__ == "__main__":
    raise SystemExit(main())
