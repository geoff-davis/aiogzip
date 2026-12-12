"""Summarize the M06 captures: lowest duration_min per benchmark, source and engine.

Usage: python analyze.py plans/benchmarks/data/2.1.0-m06
"""

import collections
import glob
import json
import os
import sys

SOURCES = ("main", "m06", "v202")
ENGINES = ("stdlib", "zlib-ng")


def load(directory):
    best = collections.defaultdict(dict)
    for path in glob.glob(os.path.join(directory, "iomicro-*.json")):
        stem = os.path.basename(path)[: -len(".json")]
        _, source, rest = stem.split("-", 2)
        engine = rest.rsplit("-", 1)[0]
        with open(path) as handle:
            capture = json.load(handle)
        if capture["status"] != "complete" or capture["source"]["target_dirty"]:
            raise SystemExit(f"unusable capture: {path}")
        for result in capture["results"]:
            key = (engine, result["name"])
            previous = best[key].get(source, float("inf"))
            best[key][source] = min(previous, result["duration_min"])
    return best


def main():
    best = load(sys.argv[1])
    for engine in ENGINES:
        print(f"\n## {engine}\n")
        print("| Benchmark | main (ms) | M06 vs main | 2.0.2 vs main |")
        print("| --- | ---: | ---: | ---: |")
        rows = sorted(name for eng, name in best if eng == engine)
        for name in rows:
            times = best[(engine, name)]
            assert set(times) == set(SOURCES), (engine, name, times)
            main_time = times["main"]
            m06 = 100 * (times["m06"] / main_time - 1)
            v202 = 100 * (times["v202"] / main_time - 1)
            print(f"| {name} | {main_time * 1000:.2f} | {m06:+.1f}% | {v202:+.1f}% |")


if __name__ == "__main__":
    main()
