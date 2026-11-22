"""Token usage from Claude Code transcripts: who makes the requests, how big their context is, what wakes them.

    python tools/usage.py ~/.claude/projects/<project slug> [days]

Reads the project's transcript files (main sessions and their subagents) of the last `days` days (default 7) and
prints three tables:

1. per day and kind (main / subagent) and model: requests, average context (input + cache read + cache write),
   cache reads, cache writes and output;
2. main sessions by what started the turn (the user, a subagent's hand-back, a background command such as the
   board watcher, an agent notification, the continuation after an auto-compaction), plus the context size
   before and right after the compactions;
3. subagents by agent type and model: how many, requests per agent, the context of the first request (the fixed
   floor: system prompt, tool definitions, instructions), the peak context and the compactions.

Every turn re-reads the whole context, so `requests x average context` is the cost driver.

A transcript holds one row per content block of a reply, each repeating the reply's `usage`: a request is counted
once, by message id and request id, with the usage of its last row. The transcript format is internal to Claude
Code and may change with any release: a dev tool for measuring, not part of the harness. Stdlib only.
"""
import collections
import datetime
import glob
import json
import os
import re
import statistics
import sys

SUMMARY = re.compile(r"<summary>(.*?)</summary>", re.S)


def usage_of(entry):
    """(key, model, context, cache read, cache write, output) of a model reply's row, else None."""
    message = entry.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not usage or message.get("model") == "<synthetic>":
        return None
    read = usage.get("cache_read_input_tokens") or 0
    write = usage.get("cache_creation_input_tokens") or 0
    context = read + write + (usage.get("input_tokens") or 0)
    key = (message.get("id"), entry.get("requestId"))
    return key, message.get("model", "?"), context, read, write, usage.get("output_tokens") or 0


def trigger_of(entry):
    """What a main-session user row starts a turn with; None for tool results and injected notes."""
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    text = (content or "").strip()
    origin = entry.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if text.startswith("This session is being continued"):
        return "after compaction"
    if kind == "peer":
        return "subagent hand-back" if "[Subagent hand-back]" in text[:400] else "other session"
    if kind == "task-notification":
        found = SUMMARY.search(text)
        return "agent notification" if found and found.group(1).startswith("Agent") else "background command"
    if kind == "human":
        return "user"
    if entry.get("isMeta"):
        return None
    return "command / other"


def read(path, since, subagent):
    """One transcript: its requests {key: row} and, for a main session, the compaction context sizes."""
    requests = {}  # key -> [day, model, context, read, write, output, trigger]
    before, after = [], []
    trigger, last_context, compactions, pending = "session start", 0, 0, False
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            stamp = entry.get("timestamp") or ""
            kind = entry.get("type")
            if kind == "system" and entry.get("subtype") == "compact_boundary" and stamp >= since:
                compactions += 1
            elif kind == "user" and not subagent and not entry.get("isSidechain"):
                started = trigger_of(entry)
                if started:
                    trigger = started
                    if started == "after compaction" and stamp >= since:
                        before.append(last_context)
                        pending = True
            elif kind == "assistant":
                found = usage_of(entry)
                if not found:
                    continue
                key, model, context, cache_read, cache_write, output = found
                last_context = context
                if stamp < since:
                    continue
                if key in requests:  # a later row of the same reply: its usage is the final one
                    requests[key][2:6] = [context, cache_read, cache_write, output]
                    continue
                if pending:
                    after.append(context)
                    pending = False
                requests[key] = [stamp[:10], model, context, cache_read, cache_write, output, trigger]
    return requests, before, after, compactions


def agent_type(path):
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
            return json.load(f).get("agentType") or "?"
    except (OSError, ValueError, AttributeError):
        return "?"


def share(part, total):
    return f"{100 * part / total:5.1f}%" if total else "     -"


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    root = argv[1]
    days = int(argv[2]) if len(argv) > 2 else 7
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat()

    by_day = collections.defaultdict(lambda: [0, 0, 0, 0, 0])      # requests, context, read, write, output
    by_trigger = collections.defaultdict(lambda: [0, 0])           # requests, read
    by_agent = collections.defaultdict(list)                       # (type, model) -> (requests, first, peak, read, compactions)
    before, after, total = [], [], 0
    for path in sorted(glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)):
        subagent = "subagents" in path.replace("\\", "/").split("/")
        requests, pre, post, compactions = read(path, since, subagent)
        if not requests:
            continue
        total += len(requests)
        rows = list(requests.values())
        for day, model, context, cache_read, cache_write, output, trigger in rows:
            sums = by_day[(day, "subagent" if subagent else "main", model)]
            sums[0] += 1; sums[1] += context; sums[2] += cache_read; sums[3] += cache_write; sums[4] += output
            if not subagent:
                by_trigger[trigger][0] += 1
                by_trigger[trigger][1] += cache_read
        if subagent:
            by_agent[(agent_type(path), rows[-1][1])].append(
                (len(rows), rows[0][2], max(r[2] for r in rows), sum(r[3] for r in rows), compactions))
        else:
            before += pre
            after += post

    print(f"{total} requests in {days} days under {root}")
    print(f"\n{'day':10} {'kind':9} {'model':24} {'reqs':>6} {'avg ctx':>9} {'cache read':>14} {'cache write':>12} {'out':>10}")
    for (day, kind, model), (n, context, cache_read, cache_write, output) in sorted(by_day.items()):
        print(f"{day:10} {kind:9} {model[:24]:24} {n:6} {context // n:9,} {cache_read:14,} {cache_write:12,} {output:10,}")
    for kind in ("main", "subagent"):
        picked = [v for k, v in by_day.items() if k[1] == kind]
        if picked:
            n = sum(v[0] for v in picked)
            print(f"{'total':10} {kind:9} {'':24} {n:6} {sum(v[1] for v in picked) // n:9,} "
                  f"{sum(v[2] for v in picked):14,} {sum(v[3] for v in picked):12,} {sum(v[4] for v in picked):10,}")

    reads = sum(v[1] for v in by_trigger.values())
    print(f"\nMain sessions by what started the turn:\n{'trigger':22} {'reqs':>6} {'cache read':>14} {'share':>6}")
    for trigger, (n, cache_read) in sorted(by_trigger.items(), key=lambda item: -item[1][1]):
        print(f"{trigger:22} {n:6} {cache_read:14,} {share(cache_read, reads)}")
    if before and after:
        print(f"{len(before)} compactions: context before, median {statistics.median(before):,.0f}; "
              f"first request after, median {statistics.median(after):,.0f}")

    reads = sum(a[3] for agents in by_agent.values() for a in agents)
    print(f"\nSubagents by type:\n{'type':18} {'model':20} {'agents':>6} {'med reqs':>8} {'max reqs':>8} "
          f"{'first ctx':>9} {'peak ctx':>9} {'compact':>7} {'cache read':>14} {'share':>6}")
    for (kind, model), agents in sorted(by_agent.items(), key=lambda item: -sum(a[3] for a in item[1])):
        cache_read = sum(a[3] for a in agents)
        print(f"{kind[:18]:18} {model[:20]:20} {len(agents):6} {statistics.median(a[0] for a in agents):8.0f} "
              f"{max(a[0] for a in agents):8} {statistics.median(a[1] for a in agents):9,.0f} "
              f"{statistics.median(a[2] for a in agents):9,.0f} {sum(a[4] for a in agents):7} "
              f"{cache_read:14,} {share(cache_read, reads)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
