"""Entry point: `docker run -e API_KEY=... main.py` or `python main.py`."""

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if SRC_DIR.exists() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from optisign.main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
