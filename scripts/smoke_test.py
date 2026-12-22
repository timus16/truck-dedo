"""Smoke test: ping each service /health endpoint and print a table."""

import argparse
import sys

import httpx

TARGETS = [
    ("whatsapp-gateway", "http://localhost:8003"),
    ("image-service", "http://localhost:8001"),
    ("mcp-server", "http://localhost:8002"),
    ("llm-service", "http://localhost:8000"),
    ("rag-service", "http://localhost:8004"),
    ("studio", "http://localhost:8005"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test service health endpoints")
    parser.add_argument(
        "--base-prefix",
        default="http://localhost",
        help="Replace http://localhost with this prefix (e.g. http://192.168.1.50)",
    )
    args = parser.parse_args()

    results = []
    any_failed = False

    for name, base in TARGETS:
        url = base.replace("http://localhost", args.base_prefix) + "/health"
        try:
            resp = httpx.get(url, timeout=5)
            if resp.status_code == 200:
                results.append((name, "ok", resp.text[:80]))
            else:
                results.append((name, "FAIL", f"HTTP {resp.status_code}"))
                any_failed = True
        except httpx.ConnectError:
            results.append((name, "unreachable", "connection refused"))
            any_failed = True
        except Exception as e:  # noqa: BLE001 - smoke test must report, not crash, on any probe failure
            results.append((name, "FAIL", str(e)[:80]))
            any_failed = True

    print(f"{'SERVICE':<20} {'STATUS':<15} {'DETAIL'}")
    print("-" * 60)
    for name, status, detail in results:
        print(f"{name:<20} {status:<15} {detail}")

    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
