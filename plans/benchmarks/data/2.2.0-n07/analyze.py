"""Print the tables in plans/benchmarks/v2.2.0-n07-performance-check.md."""

import json
import statistics
from pathlib import Path

HERE = Path(__file__).parent
ENGINES = ("zlib-ng", "stdlib")


def load(pattern: str) -> list[dict]:
    return [json.loads(path.read_text()) for path in sorted(HERE.glob(pattern))]


def table(old: dict, new: dict) -> None:
    print("| Benchmark | 2.1.0, ms | `main`, ms | By minimum | By median |")
    print("| --- | ---: | ---: | ---: | ---: |")
    for name, before in old.items():
        after = new[name]
        low = [min(value[0] for value in side) for side in (before, after)]
        mid = [statistics.median(v[1] for v in side) for side in (before, after)]
        print(
            f"| {name} | {low[0]:.3f} | {low[1]:.3f} "
            f"| {100 * (low[1] / low[0] - 1):+.1f}% "
            f"| {100 * (mid[1] / mid[0] - 1):+.1f}% |"
        )


def micro(source: str, engine: str) -> dict:
    result: dict = {}
    for run in load(f"micro-{source}-{engine}-r*.json"):
        for name, case in run["cases"].items():
            result.setdefault(name, []).append((case["min"], case["median"]))
    return result


def suite(source: str, engine: str) -> dict:
    result: dict = {}
    for run in load(f"suite-{source}-{engine}-r*.json"):
        for case in run["results"]:
            times = (case["duration_min"] * 1e3, case["duration"] * 1e3)
            result.setdefault(case["name"], []).append(times)
    return result


for title, reader in (("Micro-tests", micro), ("Suite", suite)):
    for engine in ENGINES:
        print(f"\n### {title}: {engine}\n")
        table(reader("v210", engine), reader("cand", engine))

print("\n### #247\n")
print("| Source | Minimum, ms | Range of minimums | Best median, ms |")
print("| --- | ---: | --- | ---: |")
for label in ("a1-plain", "cand-plain", "cand-batch", "cand-noyield", "cand-both"):
    runs = load(f"m247-{label}-r*.json")
    lows = [run["min"] for run in runs]
    best = min(run["median"] for run in runs)
    print(
        f"| {label} | {min(lows):.3f} | {min(lows):.3f} to {max(lows):.3f} "
        f"| {best:.3f} |"
    )
