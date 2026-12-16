#!/usr/bin/env python3
"""What a Claude session did and what it would cost at API prices, for Tsukuru's History.

Reading transcripts is slow pure-Python work, so Tsukuru runs this file as its own process:

    tsukuru_cost.py <transcript.jsonl> ...   prints {path: digest} as JSON
    tsukuru_cost.py --share SINCE PROJECTS '{"trees": [...], "mine": [...]}'
                                             prints how the plan's window divides (see share)

A digest is kept in a small cache keyed by the transcript's size and time, so only new or
grown sessions are read again. Subagents' transcripts (<session>/subagents/*.jsonl) count
towards their session's cost.
"""

import json
import re
import sys
from pathlib import Path

CACHE = Path.home() / ".cache" / "kuhaku" / "tsukuru-digests.json"
VERSION = 5

# Dollars per million tokens: (input, output, cache read). Cache writes cost 1.25x input
# (five minutes) or 2x input (an hour). The first matching name wins, so longer names come first.
PRICES = (
    ("fable-5-2", 8.0, 40.0, 0.20),
    ("mythos-5-2", 8.0, 40.0, 0.20),
    ("fable", 10.0, 50.0, 1.00),
    ("mythos", 10.0, 50.0, 1.00),
    ("opus-5-5", 4.0, 20.0, 0.20),
    ("opus-4-1", 15.0, 75.0, 1.50),
    ("opus-4-2", 15.0, 75.0, 1.50),
    ("opus-4-0", 15.0, 75.0, 1.50),
    ("opus", 5.0, 25.0, 0.50),
    ("sonnet-5-5", 2.0, 10.0, 0.10),
    ("sonnet-5", 2.0, 10.0, 0.20),
    ("sonnet", 3.0, 15.0, 0.30),
    ("haiku-5-5", 0.10, 0.50, 0.01),
    ("haiku-4", 1.0, 5.0, 0.10),
    ("haiku", 0.80, 4.0, 0.08),
)
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
NOT_ASKS = ("<command-", "<local-command", "Caveat:", "[Request interrupted", "<task-notification")


def price(model, usage):
    """The API price of one reply, in dollars."""
    p = next((x for x in PRICES if x[0] in (model or "")), None)
    if not p:
        return 0.0
    _, i, o, r = p
    cc = usage.get("cache_creation") or {}
    w1h = cc.get("ephemeral_1h_input_tokens") or 0
    w5m = cc.get("ephemeral_5m_input_tokens")
    if w5m is None:
        w5m = (usage.get("cache_creation_input_tokens") or 0) - w1h
    cost = (
        (usage.get("input_tokens") or 0) * i
        + (usage.get("output_tokens") or 0) * o
        + (usage.get("cache_read_input_tokens") or 0) * r
        + w5m * i * 1.25
        + w1h * i * 2
    ) / 1e6
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    return cost * (2 if usage.get("speed") == "fast" else 1) + searches * 0.01


def topic(text):
    """A session's title from what was asked, without the pasted paths and screenshot names."""
    text = re.sub(r"\S*Screenshot[ _]\d{4}-\d\d-\d\d( at \d[\d.:]*)?\.?(png|jpe?g)?", " ", text)
    text = re.sub(r"@?(~|/)\S*|\S+\.(png|jpe?g|gif|webp|pdf)\b|https?://\S+", " ", text)
    text = " ".join(text.split()).strip(" ,.:-")
    if len(text.split()) < 3:
        return ""
    if len(text) > 110:
        text = text[:110].rsplit(" ", 1)[0].rstrip(" ,.:-") + "…"
    return text[0].upper() + text[1:]


def ask_text(e):
    """The words of a message the person typed, or "" for a tool result, command echo or reminder."""
    if e.get("isMeta") or e.get("isSidechain"):
        return ""
    content = (e.get("message") or {}).get("content")
    if isinstance(content, str):
        parts = [content]
    else:
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content or []):
            return ""
        parts = [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", "\n".join(parts), flags=re.S).strip()
    return "" if text.startswith(NOT_ASKS) else text


def read(f, d, replies):
    """Add one transcript's replies and work to the digest `d`."""
    with open(f, errors="ignore") as fh:
        for line in fh:
            if '"assistant"' not in line and '"user"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            kind = e.get("type")
            ask = kind == "user" and not d["sub"] and ask_text(e)
            if ask:
                d["asks"] += 1
                d["topic"] = d["topic"] or topic(ask)
                if len(d["brief"]) < 3:
                    d["brief"].append(" ".join(ask.split())[:300])
            if kind != "assistant":
                continue
            msg = e.get("message") or {}
            usage = msg.get("usage")
            if usage and msg.get("model") != "<synthetic>":
                # A reply is written once per content block, each with the same usage: count it once.
                replies[msg.get("id") or id(e)] = (msg.get("model"), usage)
            if d["sub"]:
                continue
            for b in msg.get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                name, inp = b.get("name"), b.get("input") or {}
                if name in EDITS and (inp.get("file_path") or inp.get("notebook_path")):
                    d["_files"].add(inp.get("file_path") or inp.get("notebook_path"))
                elif name == "Bash":
                    d["runs"] += 1
                elif name in ("Agent", "Task"):
                    d["helpers"] += 1
                elif name in ("WebSearch", "WebFetch"):
                    d["web"] += 1


def digest(f):
    f = Path(f)
    d: dict = {"asks": 0, "runs": 0, "helpers": 0, "web": 0, "_files": set(), "sub": False, "topic": "", "brief": []}
    replies: dict = {}
    read(f, d, replies)
    d["sub"] = True
    for s in sorted((f.parent / f.stem / "subagents").glob("*.jsonl")):
        read(s, d, replies)
    cost, tokens = 0.0, 0
    models: dict = {}
    for model, usage in replies.values():
        c = price(model, usage)
        cost += c
        tokens += sum(usage.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens"))
        models[model] = models.get(model, 0) + c
    return {
        "asks": d["asks"],
        "topic": d["topic"],
        "brief": d["brief"],
        "files": len(d["_files"]),
        "runs": d["runs"],
        "helpers": d["helpers"],
        "web": d["web"],
        "cost": round(cost, 4),
        "tokens": tokens,
        "model": max(models, key=lambda m: models[m]) if models else "",
        "splits": splits(f),
    }


def _helper(f):
    """One helper's transcript: (first time, last time, tokens as History counts them)."""
    first = last = 0.0
    replies: dict = {}
    with open(f, errors="ignore") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            t = _when(e.get("timestamp")) if e.get("timestamp") else 0.0
            if t:
                first, last = first or t, t
            msg = e.get("message") or {}
            if e.get("type") == "assistant" and msg.get("usage") and msg.get("model") != "<synthetic>":
                replies[msg.get("id") or id(e)] = msg["usage"]
    tokens = sum(
        sum(u.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens"))
        for u in replies.values()
    )
    return first, last, tokens


def splits(f):
    """The turns in which Claude split its work into helpers: when, how many (forks and fresh ones),
    the wall time from the first helper's start to the last one's end, the helpers' summed time, the
    time saved (summed minus wall) and the helpers' tokens, counted as History counts them."""
    f = Path(f)
    turns: list = []
    calls: dict = {}  # tool use id -> what is known of that helper
    cur: list | None = None
    with open(f, errors="ignore") as fh:
        for line in fh:
            if '"user"' not in line and '"assistant"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("isSidechain"):
                continue
            kind, at = e.get("type"), _when(e.get("timestamp"))
            msg = e.get("message") or {}
            if kind == "user" and ask_text(e):
                cur = None
            elif kind == "assistant":
                for b in msg.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task"):
                        if cur is None:
                            cur = []
                            turns.append(cur)
                        fork = (b.get("input") or {}).get("subagent_type") == "fork"
                        calls[b.get("id")] = {"start": at, "end": 0.0, "fork": fork, "agent": ""}
                        cur.append(b.get("id"))
            elif kind == "user" and isinstance(msg.get("content"), list):
                r = e.get("toolUseResult") if isinstance(e.get("toolUseResult"), dict) else {}
                for c in msg["content"]:
                    h = calls.get(c.get("tool_use_id")) if isinstance(c, dict) else None
                    if h is None:
                        continue
                    h["agent"] = r.get("agentId") or h["agent"]
                    if r.get("totalDurationMs"):
                        h["end"] = h["start"] + r["totalDurationMs"] / 1000
                    elif r.get("status") not in ("async_launched", "running"):
                        h["end"] = at
    out = []
    for ids in turns:
        busy = tokens = 0.0
        starts, ends = [], []
        for i in ids:
            h = calls[i]
            sub = f.parent / f.stem / "subagents" / f"agent-{h['agent']}.jsonl"
            first, last, n = _helper(sub) if h["agent"] and sub.is_file() else (0.0, 0.0, 0)
            start, end = first or h["start"], last or h["end"]
            if end < start:
                end = start
            starts.append(start)
            ends.append(end)
            busy += end - start
            tokens += n
        wall = max(ends) - min(starts)
        out.append(
            {
                "at": min(starts),
                "n": len(ids),
                "fork": sum(1 for i in ids if calls[i]["fork"]),
                "fresh": sum(1 for i in ids if not calls[i]["fork"]),
                "ids": ids,
                "wall": round(wall, 1),
                "busy": round(busy, 1),
                "saved": round(max(0.0, busy - wall), 1),
                "tokens": int(tokens),
            }
        )
    return out


def stamp(f):
    """Changes whenever the session or one of its helpers is written to."""
    f = Path(f)
    parts = [f] + sorted((f.parent / f.stem / "subagents").glob("*.jsonl"))
    return ";".join(f"{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in parts)


def digests(files):
    try:
        cache = json.loads(CACHE.read_text())
        if cache.get("v") != VERSION:
            cache = {}
    except (OSError, ValueError):
        cache = {}
    cache["v"] = VERSION
    seen = cache.setdefault("files", {})
    out, changed = {}, False
    for f in files:
        try:
            s = stamp(f)
        except OSError:
            continue
        hit = seen.get(f)
        if not hit or hit.get("stamp") != s:
            try:
                hit = {"stamp": s, "d": digest(f)}
            except OSError:
                continue
            seen[f] = hit
            changed = True
        out[f] = hit["d"]
    if changed:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache))
        tmp.replace(CACHE)
    return out


def _when(ts):
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def window_cost(f, since):
    """What the replies in one transcript written since `since` cost at API prices, each reply once."""
    replies: dict = {}
    with open(f, errors="ignore") as fh:
        for line in fh:
            if '"assistant"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            msg = e.get("message") or {}
            if e.get("type") != "assistant" or not msg.get("usage") or msg.get("model") == "<synthetic>":
                continue
            if _when(e.get("timestamp")) >= since:
                replies[msg.get("id") or id(e)] = price(msg.get("model"), msg["usage"])
    return sum(replies.values())


def share(since, projects, trees=(), mine=()):
    """How the work since `since` (the plan's session window) divides: everything in this account's
    transcripts, the sessions on their own branch (`trees`, by transcript folder name) with their
    helpers, and the helpers of the sessions in Tsukuru's projects (`mine`). Dollars at API prices,
    which weigh the models roughly as the plan does."""
    out = {"all": 0.0, "trees": 0.0, "helpers": 0.0}
    for d in Path(projects).iterdir() if Path(projects).is_dir() else []:
        for f in d.glob("*.jsonl"):
            subs = list((d / f.stem / "subagents").glob("*.jsonl"))
            try:
                if max([f.stat().st_mtime] + [s.stat().st_mtime for s in subs]) < since:
                    continue
                main = window_cost(f, since)
                helpers = sum(window_cost(s, since) for s in subs if s.stat().st_mtime >= since)
            except OSError:
                continue
            out["all"] += main + helpers
            if d.name in trees:
                out["trees"] += main + helpers
            elif d.name in mine:
                out["helpers"] += helpers
    return {k: round(v, 4) for k, v in out.items()}


if __name__ == "__main__":
    if sys.argv[1:2] == ["--share"]:
        opts = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
        json.dump(
            share(float(sys.argv[2]), sys.argv[3], set(opts.get("trees") or ()), set(opts.get("mine") or ())),
            sys.stdout,
        )
    else:
        json.dump(digests(sys.argv[1:]), sys.stdout)
