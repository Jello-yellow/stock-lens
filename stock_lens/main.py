"""Stock Lens launcher.

Usage:
    python main.py              Start the desktop app
    python main.py --demo       Start in demo mode (simulated prices, works offline)
    python main.py --smoke      Run a synchronous self-test and exit
"""

from __future__ import annotations

import argparse
import sys
import tkinter as tk
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from ui import StockLensApp  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Stock Lens: watch, record, learn, predict stocks (no trading).")
    parser.add_argument("--smoke", action="store_true", help="Run a self-test and exit.")
    parser.add_argument("--demo", action="store_true", help="Use simulated demo data instead of live data.")
    parser.add_argument("--db", default=str(BASE / "data" / "stock_lens.db"), help="Path to the local SQLite database.")
    args = parser.parse_args()

    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    app = StockLensApp(root, Path(args.db), smoke=args.smoke, force_demo=args.demo)
    if args.smoke:
        app.run_smoke()
    else:
        root.mainloop()


if __name__ == "__main__":
    main()
