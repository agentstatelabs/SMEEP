#!/usr/bin/env python3
"""
Compare OpenClaw benchmark results across two hardware platforms.

Usage:
  python3 compare-bench.py <bench-a.json> <bench-b.json> [--label-a "Jetson"] [--label-b "H4 Ultra"]

Outputs a side-by-side table of:
  - Pass rate
  - Avg task duration (ms)
  - Avg output tokens/sec  (output_tokens / elapsed_s, agent tasks only)
  - Avg input tokens       (context size per call)

Models only on one platform are shown in a separate section.
"""

import argparse
import json
import sys


def load(path):
    with open(path) as f:
        return json.load(f)


def model_stats(run: dict) -> dict:
    """Compute aggregate stats for one model's run."""
    passes = 0
    total = 0
    durations = []
    out_toks = []
    in_toks = []

    for tid, r in run.items():
        status = r.get("status")
        if status == "SKIP":
            continue
        total += 1
        if status == "PASS":
            passes += 1
        ms = r.get("ms") or 0
        if status not in ("TIMEOUT", "LOAD_FAIL", "ERR") and ms > 0:
            durations.append(ms)
        ot = r.get("output_tokens")
        it = r.get("input_tokens")
        if ot is not None and ms and ms > 0 and status not in ("TIMEOUT", "LOAD_FAIL"):
            out_toks.append((ot, ms))
        if it is not None and status not in ("TIMEOUT", "LOAD_FAIL"):
            in_toks.append(it)

    avg_ms = int(sum(durations) / len(durations)) if durations else None
    # tokens/sec: sum(output_tokens) / sum(elapsed_s) — weighted average
    tps = (sum(t for t, _ in out_toks) / sum(m / 1000 for _, m in out_toks)
           if out_toks else None)
    avg_in = int(sum(in_toks) / len(in_toks)) if in_toks else None

    return {
        "passes": passes,
        "total": total,
        "avg_ms": avg_ms,
        "tps": tps,
        "avg_in_tokens": avg_in,
    }


def fmt_ms(ms):
    if ms is None:
        return "—"
    if ms >= 60_000:
        return f"{ms/1000:.0f}s"
    return f"{ms/1000:.1f}s"


def fmt_tps(tps):
    if tps is None:
        return "—"
    return f"{tps:.1f} tok/s"


def fmt_score(s):
    return f"{s['passes']}/{s['total']}"


def fmt_in(avg_in):
    if avg_in is None:
        return "—"
    return f"{avg_in:,}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("bench_a")
    parser.add_argument("bench_b")
    parser.add_argument("--label-a", default="Platform A")
    parser.add_argument("--label-b", default="Platform B")
    args = parser.parse_args()

    a = load(args.bench_a)
    b = load(args.bench_b)

    label_a = args.label_a
    label_b = args.label_b

    runs_a = a.get("runs", {})
    runs_b = b.get("runs", {})

    models_a = set(runs_a)
    models_b = set(runs_b)
    shared = sorted(models_a & models_b)
    only_a = sorted(models_a - models_b)
    only_b = sorted(models_b - models_a)

    # ── Header ────────────────────────────────────────────────────────────────
    ts_a = a.get("timestamp", "?")
    ts_b = b.get("timestamp", "?")
    print(f"\nBenchmark Comparison")
    print(f"  {label_a:20s} — {ts_a}")
    print(f"  {label_b:20s} — {ts_b}")

    # ── Shared models ─────────────────────────────────────────────────────────
    if shared:
        print(f"\n{'═'*92}")
        print(f"Models on both platforms")
        print(f"{'═'*92}")

        col = 22
        h1 = f"{'Model':<{col}}"
        h2 = f"  {'Score':>7}  {'AvgTime':>8}  {'Tok/s':>9}  {'AvgIn':>7}"
        print(f"\n{h1}  {label_a:^33}  {label_b:^33}")
        print(f"{'─'*col}  {'Score':>7}  {'AvgTime':>8}  {'Tok/s':>9}  {'AvgIn':>7}"
              f"  {'Score':>7}  {'AvgTime':>8}  {'Tok/s':>9}  {'AvgIn':>7}")

        for model in shared:
            sa = model_stats(runs_a[model])
            sb = model_stats(runs_b[model])

            # Highlight winner on tok/s
            tps_a = sa["tps"]
            tps_b = sb["tps"]
            if tps_a and tps_b:
                faster_a = "▲ " if tps_a > tps_b else "  "
                faster_b = "▲ " if tps_b > tps_a else "  "
            else:
                faster_a = faster_b = "  "

            print(
                f"{model:<{col}}"
                f"  {fmt_score(sa):>7}  {fmt_ms(sa['avg_ms']):>8}  "
                f"{faster_a}{fmt_tps(sa['tps']):>7}  {fmt_in(sa['avg_in_tokens']):>7}"
                f"  {fmt_score(sb):>7}  {fmt_ms(sb['avg_ms']):>8}  "
                f"{faster_b}{fmt_tps(sb['tps']):>7}  {fmt_in(sb['avg_in_tokens']):>7}"
            )

        # Speed summary
        print()
        tps_gains = []
        for model in shared:
            sa = model_stats(runs_a[model])
            sb = model_stats(runs_b[model])
            if sa["tps"] and sb["tps"]:
                ratio = sb["tps"] / sa["tps"]
                tps_gains.append((model, sa["tps"], sb["tps"], ratio))

        if tps_gains:
            print("Tok/s comparison (▲ = faster):")
            for model, ta, tb, ratio in sorted(tps_gains, key=lambda x: -x[3]):
                winner = label_b if ratio > 1 else label_a
                bar = ratio if ratio >= 1 else 1 / ratio
                print(f"  {model:<{col}}  {label_a}: {ta:5.1f}  {label_b}: {tb:5.1f}"
                      f"  → {winner} is {bar:.1f}× faster")

    # ── Platform-only models ──────────────────────────────────────────────────
    for label, models, runs in [
        (label_a, only_a, runs_a),
        (label_b, only_b, runs_b),
    ]:
        if not models:
            continue
        print(f"\n{'─'*60}")
        print(f"Models only on {label}")
        print(f"{'─'*60}")
        col = 22
        print(f"\n{'Model':<{col}}  {'Score':>7}  {'AvgTime':>8}  {'Tok/s':>9}  {'AvgIn':>7}")
        for model in models:
            s = model_stats(runs[model])
            print(
                f"{model:<{col}}"
                f"  {fmt_score(s):>7}  {fmt_ms(s['avg_ms']):>8}"
                f"  {fmt_tps(s['tps']):>9}  {fmt_in(s['avg_in_tokens']):>7}"
            )

    print()


if __name__ == "__main__":
    main()
