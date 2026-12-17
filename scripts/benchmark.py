#!/usr/bin/env python3
"""
Benchmark for Bazar.com (Lab 2).

Step 1 - measure (run it once per frontend configuration):
    python scripts/benchmark.py run --label with_cache
    python scripts/benchmark.py run --label no_cache

Step 2 - build the table and the plots in docs/:
    python scripts/benchmark.py report

What "run" measures (all requests go through the frontend, except the
direct catalog updates that simulate "new stock arrives"):
  1. info latency: cache HIT vs cache MISS
  2. purchase latency
  3. cache consistency: after a catalog update, does the frontend return
     the NEW value? (stale reads must be 0) and how long does the first
     request after the invalidation take (cache miss)?
  4. cost of one invalidate call
"""
import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"
session = requests.Session()


# ---------------------------------------------------------------- helpers

def die(message):
    print(f"\nERROR: {message}", file=sys.stderr)
    sys.exit(1)


def timed(method, url, **kwargs):
    """Send a request; return (milliseconds, response)."""
    start = time.perf_counter()
    response = session.request(method, url, timeout=10, **kwargs)
    return (time.perf_counter() - start) * 1000, response


def summarize(values):
    """Basic statistics of a list of latencies (ms)."""
    if not values:
        return None
    ordered = sorted(values)
    p95_index = min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))
    return {
        "count": len(values),
        "mean": round(statistics.mean(values), 3),
        "median": round(statistics.median(values), 3),
        "p95": round(ordered[p95_index], 3),
        "min": round(ordered[0], 3),
        "max": round(ordered[-1], 3),
        "stdev": round(statistics.stdev(values), 3) if len(values) > 1 else 0,
    }


def check_services(frontend, catalog):
    for name, url in (("frontend", frontend), ("catalog", catalog)):
        try:
            session.get(f"{url}/health", timeout=3).raise_for_status()
        except requests.RequestException:
            die(f"the {name} is not reachable at {url}. Start it first.")


# ------------------------------------------------------------ experiments

def info_experiment(frontend, ids, n):
    """Sequential info requests; split the latencies by cache HIT / MISS."""
    hit, miss, every = [], [], []
    for i in range(n):
        ms, resp = timed("GET", f"{frontend}/info/{ids[i % len(ids)]}")
        if resp.status_code != 200:
            die(f"info returned {resp.status_code}")
        every.append(ms)
        (hit if resp.headers.get("X-Cache") == "HIT" else miss).append(ms)
    return {"all": summarize(every), "hit": summarize(hit),
            "miss": summarize(miss)}


def purchase_experiment(frontend, catalog, item, n):
    """n purchases. Stock is first increased by n (and ends the same)."""
    _, resp = timed("POST", f"{catalog}/update/{item}",
                    json={"quantity_delta": n})
    if resp.status_code != 200:
        die(f"could not restock the catalog ({resp.status_code})")

    times, failed = [], 0
    for _ in range(n):
        ms, resp = timed("POST", f"{frontend}/purchase/{item}")
        if resp.status_code == 200:
            times.append(ms)
        else:
            failed += 1
    return {"latency": summarize(times), "failed": failed}


def consistency_experiment(frontend, catalog, item, rounds):
    """Warm the cache, change the price at the catalog, read it again."""
    _, resp = timed("GET", f"{catalog}/info/{item}")
    original = resp.json()["price"]

    update_ms, first_read_ms, next_read_ms = [], [], []
    stale = 0
    for r in range(rounds):
        timed("GET", f"{frontend}/info/{item}")      # warm the cache
        timed("GET", f"{frontend}/info/{item}")

        new_price = original + r + 1
        ms, resp = timed("POST", f"{catalog}/update/{item}",
                         json={"price": new_price})
        if resp.status_code != 200:
            die(f"catalog update failed ({resp.status_code})")
        update_ms.append(ms)

        # first read after the write: must show the NEW price
        ms, resp = timed("GET", f"{frontend}/info/{item}")
        first_read_ms.append(ms)
        if resp.json()["price"] != new_price:
            stale += 1

        ms, _ = timed("GET", f"{frontend}/info/{item}")   # cached again
        next_read_ms.append(ms)

    timed("POST", f"{catalog}/update/{item}", json={"price": original})
    return {
        "rounds": rounds,
        "stale_reads": stale,
        "catalog_update": summarize(update_ms),
        "first_read_after_update": summarize(first_read_ms),
        "second_read_after_update": summarize(next_read_ms),
    }


def invalidate_experiment(frontend, item, n):
    """Cost of one /invalidate call (what the catalog pays per write)."""
    times = []
    for _ in range(n):
        ms, resp = timed("POST", f"{frontend}/invalidate/{item}")
        if resp.status_code != 200:
            die(f"invalidate returned {resp.status_code}")
        times.append(ms)
    return summarize(times)


# ---------------------------------------------------------------- commands

def run(args):
    frontend, catalog = args.frontend.rstrip("/"), args.catalog.rstrip("/")
    check_services(frontend, catalog)
    ids = [1, 2, 3, 4]

    print(f"Running benchmark '{args.label}' ...")
    for i in ids:                                    # start from empty cache
        session.post(f"{frontend}/invalidate/{i}")
    for i in range(10):                              # warm-up (not measured)
        session.get(f"{frontend}/info/{ids[i % len(ids)]}")
    for i in ids:
        session.post(f"{frontend}/invalidate/{i}")

    print(f"  1/4 info x{args.requests}")
    info = info_experiment(frontend, ids, args.requests)
    print(f"  2/4 purchase x{args.purchases}")
    purchase = purchase_experiment(frontend, catalog, 1, args.purchases)
    print(f"  3/4 consistency x{args.rounds}")
    consistency = consistency_experiment(frontend, catalog, 2, args.rounds)
    print("  4/4 invalidate x30")
    invalidate = invalidate_experiment(frontend, 2, 30)

    cache_stats = session.get(f"{frontend}/cache/stats", timeout=5).json()

    result = {
        "label": args.label,
        "date": datetime.now().isoformat(timespec="seconds"),
        "cache_enabled": cache_stats.get("enabled"),
        "info": info,
        "purchase": purchase,
        "consistency": consistency,
        "invalidate_call": invalidate,
        "cache_stats": cache_stats,
    }
    DOCS_DIR.mkdir(exist_ok=True)
    path = DOCS_DIR / f"benchmark_{args.label}.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(f"\nSaved {path}")
    print(f"  info mean            : {info['all']['mean']} ms")
    if info["hit"]:
        print(f"  info cache HIT mean  : {info['hit']['mean']} ms")
    if info["miss"]:
        print(f"  info cache MISS mean : {info['miss']['mean']} ms")
    print(f"  purchase mean        : {purchase['latency']['mean']} ms "
          f"({purchase['failed']} failed)")
    print(f"  stale reads          : {consistency['stale_reads']} / "
          f"{consistency['rounds']}")


def load(label):
    path = DOCS_DIR / f"benchmark_{label}.json"
    if not path.exists():
        die(f"{path.name} not found. Run: "
            f"python scripts/benchmark.py run --label {label}")
    return json.loads(path.read_text(encoding="utf-8"))


def report(_args):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    base, cached = load("no_cache"), load("with_cache")

    def speedup(slow, fast):
        return f"{slow / fast:.1f}x" if fast else "-"

    rows = [
        ("info: average response time (ms)",
         base["info"]["all"]["mean"], cached["info"]["all"]["mean"]),
        ("info: median (ms)",
         base["info"]["all"]["median"], cached["info"]["all"]["median"]),
        ("info: 95th percentile (ms)",
         base["info"]["all"]["p95"], cached["info"]["all"]["p95"]),
        ("purchase: average response time (ms)",
         base["purchase"]["latency"]["mean"],
         cached["purchase"]["latency"]["mean"]),
    ]

    lines = [
        "# Benchmark results", "",
        "## 1. Response time with and without caching", "",
        "| Metric | Without cache | With cache | Speedup |",
        "|---|---|---|---|",
    ]
    for name, a, b in rows:
        lines.append(f"| {name} | {a} | {b} | {speedup(a, b)} |")

    c = cached["consistency"]
    hit, miss = cached["info"]["hit"], cached["info"]["miss"]
    lines += [
        "", "## 2. Cache consistency and its overhead (with cache)", "",
        "| Measurement | Value |", "|---|---|",
        f"| Stale reads after a catalog update | "
        f"{c['stale_reads']} / {c['rounds']} |",
        f"| Cache HIT latency, mean (ms) | {hit['mean'] if hit else '-'} |",
        f"| Cache MISS latency, mean (ms) | {miss['mean'] if miss else '-'} |",
        f"| First read after an update (cache miss), mean (ms) | "
        f"{c['first_read_after_update']['mean']} |",
        f"| Second read after the update (cache hit), mean (ms) | "
        f"{c['second_read_after_update']['mean']} |",
        f"| Catalog update (includes its invalidate call), mean (ms) | "
        f"{c['catalog_update']['mean']} |",
        f"| One /invalidate call, mean (ms) | "
        f"{cached['invalidate_call']['mean']} |",
        "",
        f"Stale reads without cache (sanity check): "
        f"{base['consistency']['stale_reads']} / "
        f"{base['consistency']['rounds']}",
    ]
    out = DOCS_DIR / "benchmark_results.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Plot 1: with vs without cache
    labels = ["info (avg)", "purchase (avg)"]
    no_cache = [base["info"]["all"]["mean"],
                base["purchase"]["latency"]["mean"]]
    with_cache = [cached["info"]["all"]["mean"],
                  cached["purchase"]["latency"]["mean"]]
    x = range(len(labels))
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.bar([i - 0.2 for i in x], no_cache, 0.4, label="Without cache")
    ax.bar([i + 0.2 for i in x], with_cache, 0.4, label="With cache")
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels)
    ax.set_ylabel("Response time (ms)")
    ax.set_title("Response time with and without caching")
    ax.legend()
    fig.tight_layout()
    fig.savefig(DOCS_DIR / "benchmark_response_time.png", dpi=150)
    plt.close(fig)

    # Plot 2: cost of the consistency operations
    names = ["Cache hit", "Cache miss", "First read\nafter update",
             "Catalog update\n(+ invalidate)", "One invalidate\ncall"]
    values = [
        hit["mean"] if hit else 0,
        miss["mean"] if miss else 0,
        c["first_read_after_update"]["mean"],
        c["catalog_update"]["mean"],
        cached["invalidate_call"]["mean"],
    ]
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar(names, values, color="tab:blue")
    ax.set_ylabel("Latency (ms)")
    ax.set_title("Cost of cache consistency operations")
    fig.tight_layout()
    fig.savefig(DOCS_DIR / "benchmark_consistency.png", dpi=150)
    plt.close(fig)

    print(f"Saved {out}")
    print(f"Saved {DOCS_DIR / 'benchmark_response_time.png'}")
    print(f"Saved {DOCS_DIR / 'benchmark_consistency.png'}")


def main():
    parser = argparse.ArgumentParser(description="Bazar.com benchmark")
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser("run", help="measure the running system")
    run_cmd.add_argument("--label", required=True,
                         choices=["with_cache", "no_cache"],
                         help="which frontend configuration is running")
    run_cmd.add_argument("--frontend", default="http://127.0.0.1:5000")
    run_cmd.add_argument("--catalog", default="http://127.0.0.1:5001",
                         help="the catalog PRIMARY (used for updates)")
    run_cmd.add_argument("--requests", type=int, default=200)
    run_cmd.add_argument("--purchases", type=int, default=20)
    run_cmd.add_argument("--rounds", type=int, default=20)
    run_cmd.set_defaults(func=run)

    report_cmd = sub.add_parser("report", help="build table and plots")
    report_cmd.set_defaults(func=report)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()