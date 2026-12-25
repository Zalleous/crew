#!/usr/bin/env python3
"""List-price cost of given sessions, main thread and subagents apart. Read-only.

    python3 session_cost.py <session id prefix>...

shortcut: Opus 5.6 priced as 5.5, Haiku at its price up to 100K tokens; add a row to PRICE when that changes.
"""
import collections
import sys

import usage as U

# $ per million tokens
PRICE = {"opus": {"input": 4, "read": 0.2, "w5m": 5, "w1h": 8, "out": 20},
         "sonnet": {"input": 2, "read": 0.1, "w5m": 2.5, "w1h": 4, "out": 10},
         "haiku": {"input": 0.1, "read": 0.01, "w5m": 0.125, "w1h": 0.2, "out": 0.5}}


def cost(paths):
    """Dollars by main/sub, requests by (main/sub, model), dollars by token type, compactions."""
    usd, requests, kinds, compactions = collections.Counter(), collections.Counter(), collections.Counter(), 0
    for path in paths:
        who = "sub" if "/subagents/" in path else "main"
        for kind, val in U.parse(path):
            if kind == "compact":
                compactions += 1
            elif kind == "request":
                model, u = val
                price = next((p for name, p in PRICE.items() if name in model), None)
                if price is None:
                    raise ValueError(f"no price for {model}")
                requests[who, model] += 1
                for k, n in U.tokens(u).items():
                    usd[who] += n * price[k] / 1e6
                    kinds[k] += n * price[k] / 1e6
    return usd, requests, kinds, compactions


def main(prefixes):
    if not prefixes:
        sys.exit(__doc__)
    for prefix in prefixes:
        try:
            usd, requests, kinds, compactions = cost(
                path for _, rel, path in U.transcripts() if rel.split("/")[1].startswith(prefix))
        except ValueError as e:
            sys.exit(str(e))
        print(f"{prefix}: ${sum(usd.values()):.2f} (main ${usd['main']:.2f}, sub ${usd['sub']:.2f}), {compactions} compactions")
        print("  requests:", ", ".join(f"{w} {m} {n}" for (w, m), n in requests.items()) or "none")
        print("  by type:", ", ".join(f"{k} ${v:.2f}" for k, v in kinds.items()))


if __name__ == "__main__":
    main(sys.argv[1:])
