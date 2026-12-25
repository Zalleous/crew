#!/usr/bin/env python3
"""Claude Code token usage report from local transcripts. Read-only.

    python3 usage.py [days]   (default 21)

Main thread and subagents are counted separately, so delegating work does not
look like a saving when it only moves the reads. One API response is stored as
several records (one per content block) that repeat the same usage: count each
message id once.

Cost is weighted by relative API price (input = 1): cache read 0.1, 5 min write
1.25, 1 h write 2, output 5. A stand-in for Max quota, which is not published.

Covers this machine's ~/.claude/projects and the other machine's copy synced
into ~/.claude/peer-projects/<host>/. The helpers below (transcripts, records,
typed_prompt, assistant_text, SECRET) are shared with improve_prep.py and the
sessions skill.
"""
import collections
import datetime
import glob
import json
import os
import re
import socket
import statistics
import sys

W = {"input": 1, "read": 0.1, "w5m": 1.25, "w1h": 2, "out": 5}
ROOT = os.path.expanduser("~/.claude")
HOST = socket.gethostname()
# Recorded as user messages but not typed: slash commands, their output, agent
# results, shell escapes, interruptions and pasted-image placeholders.
NOT_TYPED = ("<command-name>", "<local-command-", "<task-notification>", "<system-reminder>",
             "<bash-", "[Request interrupted", "[Image")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
SLASH = re.compile(r"/[\w:-]+(\s|$)")
SECRET = re.compile(
    r"sk-ant-[\w-]{20,}|sk-[A-Za-z0-9]{32,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}"
    r"|glpat-[\w-]{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{35}|ya29\.[\w-]{20,}"
    r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b[0-9a-f]{40,}\b"
    r"|(?i:bearer\s+[\w.~+/-]{20,}|(?:api[_-]?key|token|secret|passw(?:or)?d)\s*[:=]\s*['\"]?[^\s'\"]{8,})")


def transcripts(root=ROOT):
    """Yield (host, rel, path) for every transcript, local first, then each peer's copy.

    rel is the path under the projects dir: <slug>/<session>.jsonl, or
    <slug>/<session>/subagents/agent-*.jsonl for subagents.
    """
    base = f"{root}/projects/"
    for path in glob.glob(f"{base}**/*.jsonl", recursive=True):
        yield HOST, path[len(base):], path
    for peer in sorted(glob.glob(f"{root}/peer-projects/*/")):
        host = os.path.basename(peer.rstrip("/"))
        for path in glob.glob(f"{peer}**/*.jsonl", recursive=True):
            yield host, path[len(peer):], path


def records(path, start=0):
    """Yield (end offset, record) per complete JSON line from byte offset start.

    A trailing line without its newline is still being written: it is left for
    the next read.
    """
    with open(path, "rb") as f:
        f.seek(start)
        pos = start
        for line in f:
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            try:
                yield pos, json.loads(line)
            except ValueError:
                continue


def typed_prompt(r):
    """The text the user typed, or None for tool results, hook, system and command
    records, compaction summaries, agent prompts (headless sdk runs, subagent briefs)."""
    if r.get("type") != "user" or r.get("isMeta") or r.get("isCompactSummary") or r.get("isSidechain"):
        return None
    if (r.get("origin") or {}).get("kind", "human") != "human" or r.get("promptSource") == "sdk":
        return None
    c = (r.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return None
        c = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"
                      and not b.get("text", "").startswith(NOT_TYPED))
    if not isinstance(c, str):
        return None
    c = REMINDER.sub("", c).strip()
    return c if c and not c.startswith(NOT_TYPED) and not SLASH.match(c) else None


def assistant_text(r):
    """The text blocks of an assistant record: no tool calls, no thinking, no API errors."""
    m = r.get("message") if isinstance(r.get("message"), dict) else {}
    if r.get("type") != "assistant" or m.get("model") == "<synthetic>" or not isinstance(m.get("content"), list):
        return ""
    return "\n".join(b.get("text", "") for b in m["content"]
                     if isinstance(b, dict) and b.get("type") == "text").strip()


def project(rel):
    """Display name of a project slug: -home-me-code-dash -> code-dash, home -> ~."""
    return re.sub(r"^-home-[^-]+-?", "", rel.split("/")[0]) or "~"


def local(ts):
    """UTC transcript timestamp as local 'YYYY-MM-DD HH:MM'."""
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts[:16]


def clip(text, n):
    """One line of at most n characters."""
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 3] + "..."


def classify(r, seen):
    """(kind, value) for one record: an API response (once per message id in seen),
    a compaction, a user string message or a usage-limit hit. None otherwise."""
    m = r.get("message") if isinstance(r.get("message"), dict) else {}
    if r.get("type") == "system" and r.get("subtype") == "compact_boundary":
        return "compact", (r.get("compactMetadata") or {}).get("trigger", "?")
    if r.get("type") == "user" and isinstance(m.get("content"), str) and not r.get("isMeta"):
        return "prompt", m["content"]
    if r.get("type") == "assistant" and m.get("usage") and m.get("id") not in seen:
        seen.add(m.get("id"))
        if m.get("model") == "<synthetic>":
            text = json.dumps(m.get("content"))
            if "hit your" in text and "limit" in text:
                return "limit", r.get("timestamp", "")[:16]
            return None
        return "request", (m.get("model", "?"), m["usage"])
    return None


def parse(path):
    """Yield (kind, value) per API response, per compaction, per user string message."""
    seen = set()
    for _, r in records(path):
        hit = classify(r, seen)
        if hit:
            yield hit


def tokens(u):
    cc = u.get("cache_creation") or {}
    w1h = cc.get("ephemeral_1h_input_tokens") or 0
    w5m = cc.get("ephemeral_5m_input_tokens") or 0
    rest = (u.get("cache_creation_input_tokens") or 0) - w1h - w5m
    return {
        "input": u.get("input_tokens") or 0,
        "read": u.get("cache_read_input_tokens") or 0,
        "w5m": w5m + max(rest, 0),
        "w1h": w1h,
        "out": u.get("output_tokens") or 0,
    }


def cost(t):
    return sum(t[k] * W[k] for k in W)


def human(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else f"{n:.0f}"


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p / 100))] if xs else 0


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 21
    cutoff = datetime.datetime.now().timestamp() - days * 86400
    groups = {"main": collections.Counter(), "subagents": collections.Counter()}
    ctx, firsts, models, compacts = [], [], collections.Counter(), collections.Counter()
    sessions, limits, prompts = collections.Counter(), [], 0

    for host, name, path in transcripts():
        if os.path.getmtime(path) < cutoff:
            continue
        sub = "/subagents/" in path
        if host != HOST:
            name = f"{host}:{name}"
        first = True
        for kind, val in parse(path):
            if kind == "compact" and not sub:
                compacts[val] += 1
            elif kind == "prompt" and not sub:
                prompts += 1
            elif kind == "limit":
                limits.append(f"{val} {name.split('/')[0]}")
            elif kind == "request":
                model, u = val
                t = tokens(u)
                groups["subagents" if sub else "main"].update(t)
                models[model] += cost(t)
                sessions[name.split("/subagents/")[0].removesuffix(".jsonl")] += cost(t)
                if not sub:
                    size = t["input"] + t["read"] + t["w5m"] + t["w1h"]
                    ctx.append(size)
                    if first:
                        firsts.append(size)
                first = False

    main_t = groups["main"]
    requests = len(ctx)
    total = sum(cost(g) for g in groups.values())
    print(f"Last {days} days")
    print(f"  main thread: {requests} requests, {prompts} typed prompts, "
          f"{requests / max(prompts, 1):.1f} requests per prompt")
    print(f"  context per request: median {human(statistics.median(ctx) if ctx else 0)}, "
          f"p90 {human(pct(ctx, 90))}, max {human(max(ctx, default=0))}")
    print(f"  session baseline (first request): median {human(statistics.median(firsts) if firsts else 0)}")
    print(f"  reads per typed prompt: {human(main_t['read'] / max(prompts, 1))}")
    print(f"  compactions: {dict(compacts)}")
    print(f"Cost-weighted (input-token equivalents), total {human(total)}")
    for g, t in groups.items():
        parts = ", ".join(f"{k} {human(t[k] * W[k])}" for k in W)
        print(f"  {g}: {human(cost(t))} ({parts})")
    print("  by model: " + ", ".join(f"{m} {c / total:.0%}" for m, c in models.most_common() if total))
    print("Top sessions by cost:")
    for name, c in sessions.most_common(10):
        print(f"  {human(c):>7}  {name}")
    print(f"Usage-limit messages: {len(limits)}")
    for line in sorted(set(limits)):
        print(f"  {line}")


if __name__ == "__main__":
    main()
