"""Standalone asyncio + httpx benchmark for llm-service /generate.

Pure stdlib + httpx - no locust, no pytest. Measures RPS and p50/p95/p99
latency against a running llm-service (stub or vLLM-backed).

Usage:
    python load/bench_llm.py                                # 200 requests, 8 workers
    python load/bench_llm.py --concurrency 16 --requests 500
    python load/bench_llm.py --duration 30                  # time-bounded mode
    python load/bench_llm.py --url http://localhost:8000/generate \
        --prompt "how much is a used Actros?"

Expected numbers (see load/README.md): stub backend p95 < 50 ms at
concurrency 8 on a laptop; vLLM-backed p95 depends on GPU and batching.
"""

import argparse
import asyncio
import time

import httpx

DEFAULT_URL = "http://localhost:8000/generate"
DEFAULT_PROMPT = "tell me about trucks"


def _percentile(sorted_values, p):
    """Nearest-rank percentile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    idx = min(round(p / 100.0 * (len(sorted_values) - 1)), len(sorted_values) - 1)
    return sorted_values[idx]


async def _worker(client, url, payload, stop_event, state):
    """Issue requests until the total is reached (requests mode) or stop is set."""
    while not stop_event.is_set():
        if state["limit"] is not None and state["done"] >= state["limit"]:
            return
        state["done"] += 1
        start = time.perf_counter()
        ok = False
        try:
            resp = await client.post(url, json=payload)
            ok = resp.status_code == 200
        except httpx.HTTPError:
            ok = False
        state["results"].append((time.perf_counter() - start, ok))


async def _run(url, payload, concurrency, requests, duration):
    state = {
        "done": 0,
        "limit": None if duration else requests,
        "results": [],
    }
    stop_event = asyncio.Event()
    async with httpx.AsyncClient(timeout=120.0) as client:
        started = time.perf_counter()
        tasks = [
            asyncio.create_task(_worker(client, url, payload, stop_event, state))
            for _ in range(concurrency)
        ]
        if duration:
            async def _timer():
                await asyncio.sleep(duration)
                stop_event.set()

            timer_task = asyncio.create_task(_timer())
            await asyncio.gather(*tasks, return_exceptions=True)
            timer_task.cancel()
        else:
            await asyncio.gather(*tasks, return_exceptions=True)
        elapsed = time.perf_counter() - started
    return state["results"], elapsed


def _print_summary(args, results, elapsed):
    latencies = sorted(r[0] for r in results)
    ok = sum(1 for _, succeeded in results if succeeded)
    failed = len(results) - ok
    rps = len(results) / elapsed if elapsed > 0 else 0.0

    print("=" * 52)
    print("llm-service /generate benchmark")
    print("=" * 52)
    print(f"url:           {args.url}")
    print(f"concurrency:   {args.concurrency}")
    mode = f"duration {args.duration}s" if args.duration else f"{args.requests} requests"
    print(f"mode:          {mode}")
    print(f"total:         {len(results)} ({ok} ok, {failed} failed)")
    print(f"elapsed:       {elapsed:.2f} s")
    print(f"RPS:           {rps:.2f}")
    if latencies:
        print(f"latency p50:   {_percentile(latencies, 50) * 1000:.1f} ms")
        print(f"latency p95:   {_percentile(latencies, 95) * 1000:.1f} ms")
        print(f"latency p99:   {_percentile(latencies, 99) * 1000:.1f} ms")
        print(f"latency max:   {latencies[-1] * 1000:.1f} ms")
    if failed:
        print("NOTE: failures counted as slow-but-completed; check the server logs")


def main():
    parser = argparse.ArgumentParser(description="Benchmark llm-service /generate")
    parser.add_argument("--url", default=DEFAULT_URL, help="generate endpoint URL")
    parser.add_argument("--concurrency", type=int, default=8, help="parallel workers")
    parser.add_argument(
        "--duration", type=float, default=None, help="run for N seconds (overrides --requests)"
    )
    parser.add_argument("--requests", type=int, default=200, help="total requests")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="prompt text")
    args = parser.parse_args()

    payload = {
        "prompt": args.prompt,
        "max_tokens": 128,
        "temperature": 0.2,
    }
    results, elapsed = asyncio.run(
        _run(args.url, payload, args.concurrency, args.requests, args.duration)
    )
    _print_summary(args, results, elapsed)


if __name__ == "__main__":
    main()
