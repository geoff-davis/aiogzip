"""Summarize the M11 captures and the targeted test.

Usage: python analyze.py plans/benchmarks/data/2.1.0-m11

For each benchmark, source and engine, the figure is the lowest duration_min
across the five rounds. Cases skipped on a source (the 2.1 cases on 2.0.x)
show as n/a.
"""

import collections
import glob
import json
import os
import statistics
import sys

SOURCES = ("main", "v202", "v203")
ENGINES = ("stdlib", "zlib-ng")


def load(directory):
    best = collections.defaultdict(dict)
    for path in glob.glob(os.path.join(directory, "m11-*.json")):
        stem = os.path.basename(path)[: -len(".json")]
        _, source, rest = stem.split("-", 2)
        engine = rest.rsplit("-", 1)[0]
        with open(path) as handle:
            capture = json.load(handle)
        if capture["status"] != "complete" or capture["source"]["target_dirty"]:
            raise SystemExit(f"unusable capture: {path}")
        for result in capture["results"]:
            key = (engine, result["category"], result["name"])
            if result["metrics"].get("status") == "skipped":
                best[key].setdefault(source, None)
                continue
            value = result.get("duration_min", result["duration"])
            previous = best[key].get(source)
            best[key][source] = value if previous is None else min(previous, value)
    return best


def change(times, source):
    if times.get("main") is None or times.get(source) is None:
        return "n/a"
    return f"{100 * (times['main'] / times[source] - 1):+.1f}%"


def targeted(directory):
    samples = collections.defaultdict(lambda: collections.defaultdict(list))
    with open(os.path.join(directory, "targeted.jsonl")) as handle:
        for line in handle:
            row = json.loads(line)
            source = "main" if "/main/" in row["file"] else "v203"
            for case in ("stream", "full_read"):
                samples[(case, row["prelude"])][source].extend(row[case])
    print("\n## Targeted test (zlib-ng)\n")
    print("| Case | Warm-up | main min (ms) | v2.0.3 min (ms) | min | median |")
    print("| --- | --- | ---: | ---: | ---: | ---: |")
    for (case, prelude), by_source in sorted(samples.items()):
        main, base = by_source["main"], by_source["v203"]
        low = 100 * (min(main) / min(base) - 1)
        mid = 100 * (statistics.median(main) / statistics.median(base) - 1)
        print(
            f"| {case} | {'yes' if prelude else 'no'} | {min(main) * 1000:.3f} "
            f"| {min(base) * 1000:.3f} | {low:+.1f}% | {mid:+.1f}% |"
        )


def main():
    directory = sys.argv[1]
    best = load(directory)
    for engine in ENGINES:
        print(f"\n## {engine}\n")
        print("| Category | Benchmark | main (ms) | vs 2.0.2 | vs 2.0.3 |")
        print("| --- | --- | ---: | ---: | ---: |")
        keys = sorted(key for key in best if key[0] == engine)
        for key in keys:
            times = best[key]
            main_time = times.get("main")
            shown = f"{main_time * 1000:.2f}" if main_time is not None else "n/a"
            print(
                f"| {key[1]} | {key[2]} | {shown} | {change(times, 'v202')} "
                f"| {change(times, 'v203')} |"
            )
    targeted(directory)


if __name__ == "__main__":
    main()
