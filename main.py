"""Sandbox entrypoint for Nusantara Crypto Desk II.

The make.fun sandbox is offline and secret-free. This program only
copies the bind receipt PREDICTED.json from the repository root to the
output directory. The live trading bot is bot.py and runs on the
entrant's own machine against predicted.gg paper markets.
"""

import os
import shutil
import sys
from pathlib import Path


def main():
    source = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(source / "PREDICTED.json", output / "PREDICTED.json")
    except OSError as exc:
        print(f"cannot copy PREDICTED.json: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
