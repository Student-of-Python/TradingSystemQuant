'''
Run the linked MARL_strategy package functions from this monorepo.

1) Loads published agent weight/return CSVs and builds the meta blended
   AAPL weight series used by MarlMetaStrategy.
2) Optionally runs upstream test_stages.py if its venv deps are installed.

Usage:
  PYTHONPATH=. python scripts/run_external_marl.py
  PYTHONPATH=. python scripts/run_external_marl.py --smoke
'''
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARL = ROOT / "external" / "MARL_strategy"


def run_bridge_check() -> int:
    sys.path.insert(0, str(ROOT))
    from src.strategy.bridges.marl import MarlMetaStrategy, load_marl_blended_weights

    weights = load_marl_blended_weights("AAPL")
    strategy = MarlMetaStrategy("AAPL", weights=weights)
    print(f"MARL root: {MARL}")
    print(f"strategy_id: {strategy.strategy_id}")
    print(f"blended AAPL weights: {len(weights)} days "
          f"({weights.index.min().date()} → {weights.index.max().date()})")
    print(f"mean weight={weights.mean():.4f}  min={weights.min():.4f}  max={weights.max():.4f}")
    return 0


def run_upstream_smoke() -> int:
    test = MARL / "test_stages.py"
    if not test.exists():
        print(f"missing {test}", file=sys.stderr)
        return 1
    print("Running upstream MARL test_stages.py (needs MARL requirements)…")
    return subprocess.call([sys.executable, str(test)], cwd=str(MARL))


def main() -> int:
    parser = argparse.ArgumentParser(description="Run linked MARL strategy helpers")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Also run upstream test_stages.py (downloads data; needs deps)",
    )
    args = parser.parse_args()
    code = run_bridge_check()
    if code != 0:
        return code
    if args.smoke:
        return run_upstream_smoke()
    print("Bridge OK. Pass --smoke to run upstream stages 1–5.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
