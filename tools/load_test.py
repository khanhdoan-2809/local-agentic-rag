"""Load test: send N chats at once, and probe /health and /ready meanwhile.

It answers three questions:
- How many chats got through, how many were refused (503), how many timed out?
- How long did each kind take (p50, p95)?
- Did /health and /ready stay fast while the server was busy?

Usage:
    python tools/load_test.py --url http://127.0.0.1:8000 --chats 20 --token TOKEN

Against the real stack this calls the LLM up to N times. To experiment
without Ollama, start tools/stub_server.py (fake models, an LLM that only
sleeps) and point --url at it.

Every chat asks a slightly different question, so the answer cache can't hide
the load.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from collections import defaultdict

import httpx

PROBE_TIMEOUT_SECONDS = 15


def percentile(values: list[float], fraction: float) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[round(fraction * 100) - 1]


async def one_chat(client: httpx.AsyncClient, number: int, message: str) -> tuple[str, float]:
    started = time.perf_counter()

    try:
        response = await client.post("/api/v1/chat", json={"message": f"{message} (#{number})"})
        outcome = str(response.status_code)
    except httpx.HTTPError as exc:
        outcome = type(exc).__name__

    return outcome, time.perf_counter() - started


async def probe(
    client: httpx.AsyncClient, path: str, stop: asyncio.Event, every: float
) -> list[float]:
    """GET path every `every` seconds until stop is set. Returns the latencies."""

    latencies: list[float] = []

    while not stop.is_set():
        started = time.perf_counter()
        try:
            await client.get(path, timeout=PROBE_TIMEOUT_SECONDS)
        except httpx.HTTPError:
            pass  # a timeout still counts, with its (long) latency
        latencies.append(time.perf_counter() - started)

        try:
            await asyncio.wait_for(stop.wait(), timeout=every)
        except TimeoutError:
            pass

    return latencies


async def run(args: argparse.Namespace) -> None:
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    limits = httpx.Limits(max_connections=args.chats + 10)

    async with httpx.AsyncClient(
        base_url=args.url, headers=headers, limits=limits, timeout=args.timeout
    ) as client:

        stop = asyncio.Event()
        probes = {
            path: asyncio.create_task(probe(client, path, stop, args.probe_every))
            for path in ("/health", "/ready")
        }

        started = time.perf_counter()
        results = await asyncio.gather(
            *(one_chat(client, number, args.message) for number in range(1, args.chats + 1))
        )
        elapsed = time.perf_counter() - started

        stop.set()
        probe_latencies = {path: await task for path, task in probes.items()}

    by_outcome: dict[str, list[float]] = defaultdict(list)
    for outcome, seconds in results:
        by_outcome[outcome].append(seconds)

    print(f"\n{args.chats} chats sent at once, all done in {elapsed:.1f} s\n")
    print(f"  {'status':<16}{'count':>6}{'p50':>10}{'p95':>10}{'max':>10}")
    for outcome in sorted(by_outcome):
        times = by_outcome[outcome]
        print(
            f"  {outcome:<16}{len(times):>6}"
            f"{percentile(times, 0.5):>9.2f}s{percentile(times, 0.95):>9.2f}s{max(times):>9.2f}s"
        )

    print("\nProbes while the chats ran (a slow /health gets a server restarted):\n")
    for path, times in probe_latencies.items():
        if times:
            print(
                f"  {path:<10} n={len(times):<4} p50 {percentile(times, 0.5) * 1000:7.0f} ms"
                f"   max {max(times) * 1000:7.0f} ms"
            )
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--chats", type=int, default=20, help="chats sent at the same time")
    parser.add_argument("--token", default="", help="access token from POST /api/v1/auth/login")
    parser.add_argument("--message", default="What is the maximum loan-to-value ratio?")
    parser.add_argument("--timeout", type=float, default=300, help="seconds per chat")
    parser.add_argument("--probe-every", type=float, default=0.25, help="seconds between probes")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
