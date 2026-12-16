"""Summarise runs/results.jsonl: success rate, time and cost per route and model.

Routes: rules (no AI) | recipe (no AI) | planner | planner->screen | screen
Usage:  macpilot-report [runs-dir]
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path


def route_of(r: dict) -> str:
    if r.get("route"):
        return r["route"]
    t = r.get("tier")  # rows written before the merge
    if t is None:
        return "screen"
    if r.get("escalated"):
        return "planner->screen"
    return {0: "rules", 1: "planner"}.get(t, str(t))


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    path = Path(argv[0] if argv else "runs") / "results.jsonl"
    if not path.exists():
        raise SystemExit(f"No runs yet ({path} not found).")
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    by = defaultdict(list)
    for r in rows:
        by[(route_of(r), r.get("model", "-"), str(r.get("effort", "-")), str(r.get("width", "-")))].append(r)

    print(f"{'route':<16}{'model':<20}{'effort':<8}{'width':<7}{'runs':>5}{'pass':>6}{'partial':>8}"
          f"{'avg s':>8}{'avg $':>8}{'actions':>9}")
    for (route, model, effort, width), rs in sorted(by.items()):
        n = len(rs)
        ok = sum(r.get("verdict") == "y" for r in rs)
        part = sum(r.get("verdict") == "partial" for r in rs)
        secs = sum(r.get("wall_secs") or 0 for r in rs) / n
        costs = [r["cost_usd"] for r in rs if r.get("cost_usd") is not None]
        cost = f"{sum(costs) / len(costs):.3f}" if costs else "-"
        acts = sum(r.get("actions") or 0 for r in rs) / n
        print(f"{route:<16}{model[:19]:<20}{effort:<8}{width:<7}{n:>5}{ok:>6}{part:>8}{secs:>8.1f}{cost:>8}{acts:>9.1f}")

    print("\nper task (y=pass p=partial n=fail f=finished, not rated, x=did not finish; route in brackets):")
    tasks = defaultdict(list)
    for r in rows:
        v = (r.get("verdict") or ("f" if r.get("outcome") == "finished" else "x"))[0]
        tasks[r["task"].splitlines()[0]].append(f"{v}[{route_of(r)}]")
    for t, v in tasks.items():
        print(f"  {' '.join(v):<40} {t[:70]}")


if __name__ == "__main__":
    main()
