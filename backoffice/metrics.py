"""Per-plan metrics for meta-setup v2, built only from records and the back office's own files.

The measures are the ones Nicolás set on 2026-11-27 (decision-log.md, "The dashboard's measures for workflow v2"):
an accepted plan is one Caro approved herself and that was delivered after the final gate; a plan's model cost counts the
agents' runs only (meta-setup, judge, plan-assembly, caro-review, Caro's checklist and assistant), never his own chats;
people's time is Nicolás at $100 an hour and Caro at $80; a plan's worth is $360 (4.5 hours of Caro's by hand). Caro's
share is 60% of the price (canvas.md, Economics). Every figure names the file it comes from, so records/metrics.md is the
record behind each number. Nothing here calls an agent; reading never writes.
"""

from datetime import datetime
import json
import re
import time
from pathlib import Path

from backoffice.runlog import turn_usage

CARO_RATE, NICO_RATE, WORTH, EXPERT_SHARE = 80.0, 100.0, 360.0, 0.60
GAP_MINUTES = 10          # a pause longer than this between two messages is not counted as working time
PRICES = Path("BAIV-course/course-support/skills/run-logger/prices.md")
DEFAULT_PRICE = (2.00, 0.10, 10.00)   # GPT-6.1 Sol, the logger's default for an id it does not know
KINDS = {"meta-setup": "owner chat", "judge": "judges", "plan-assembly": "plan", "caro-review": "Caro's changes",
         "definitions": "Caro's checklist", "review-assistant": "Caro's assistant"}


def _json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _when(text):
    try:
        return datetime.strptime((text or "").replace(" ET", "").strip()[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def price_table(root):
    table = {}
    try:
        text = (Path(root) / PRICES).read_text(encoding="utf-8")
    except OSError:
        return table
    for m in re.finditer(r"^\|[^|]+\|\s*`([a-z0-9.\-]+)`\s*\|\s*\$([\d.]+)\s*\|\s*\$([\d.]+)\s*\|\s*\$([\d.]+)\s*\|", text, re.M):
        table[m[1]] = (float(m[2]), float(m[3]), float(m[4]))
    return table


def active_minutes(stamps):
    """Minutes between consecutive moments, leaving out pauses over GAP_MINUTES, plus one minute for the first."""
    stamps = sorted(s for s in stamps if s)
    if not stamps:
        return 0.0
    total = 1.0
    for a, b in zip(stamps, stamps[1:]):
        gap = (b - a).total_seconds() / 60
        if gap <= GAP_MINUTES:
            total += gap
    return total


def inputs(root):
    return _json(Path(root) / "backoffice/data/metrics-input.json", {"price_usd": None, "stores": {}})


def presence_minutes(root, slug):
    """Caro's minutes on this store's review pages: one per distinct minute in which her open, visible page reported
    her activity (static/presence.js). Only pings from the expert account count."""
    minutes = set()
    path = Path(root) / f"backoffice/data/presence/{slug}.jsonl"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                p = json.loads(line)
            except ValueError:
                continue
            if p.get("role") == "expert":
                minutes.add(int(p.get("t", 0)) // 60)
    except OSError:
        pass
    return len(minutes)


def store_metrics(root, slug, table, given):
    root, data = Path(root), Path(root) / "backoffice/data"
    chat = _json(data / f"chat/{slug}.json", {})
    m = {"store": slug, "simulated": False, "sources": {}}
    index = root / f"stores/{slug}/index.md"
    try:
        m["simulated"] = bool(re.search(r"^simulated:\s*yes", index.read_text(encoding="utf-8"), re.M | re.I))
        m["title"] = (re.search(r"^title:\s*(.+)$", index.read_text(encoding="utf-8"), re.M) or [None, slug])[1].strip()
    except OSError:
        m["title"] = slug
    # model cost, by kind, each run counted alone
    by_kind, runs, seconds = {}, 0, 0.0
    for metric in chat.get("metrics", []):
        rid = metric.get("run_id")
        full = _json(data / f"runs/{rid}.metrics.json", None) if rid else None
        if not full:
            continue
        u = turn_usage(root, full)
        read, cached, out = int(u.get("input_tokens") or 0), int(u.get("cached_input_tokens") or 0), int(u.get("output_tokens") or 0)
        fresh, cache_read, output = table.get(full.get("model") or "", DEFAULT_PRICE)
        cost = (max(read - cached, 0) * fresh + min(cached, read) * cache_read + out * output) / 1e6
        k = KINDS.get(metric.get("kind"), metric.get("kind") or "other")
        by_kind[k] = by_kind.get(k, 0.0) + cost
        runs += 1
        seconds += float(full.get("elapsed_seconds") or 0)
    m.update(model_cost=sum(by_kind.values()), cost_by_kind=by_kind, runs=runs, agent_minutes=seconds / 60)
    m["sources"]["model_cost"] = f"backoffice/data/chat/{slug}.json (metrics) and backoffice/data/runs/*.metrics.json; rows in records/run-log.md"
    # gates
    gates = [g for stage in (chat.get("gates") or {}).values() for g in stage.values() if isinstance(g, dict)]
    m["gates"] = len(gates)
    m["gates_first_try"] = sum(1 for g in gates if g.get("verdict") == "pass" and int(g.get("attempt") or 0) == 1)
    m["sources"]["gates"] = f"backoffice/data/chat/{slug}.json (gates)"
    # the owner's time in the chat
    transcript = []
    try:
        transcript = [json.loads(l) for l in (data / f"transcripts/{slug}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, ValueError):
        pass
    owner = [_when(t.get("at")) for t in transcript if t.get("who") in ("user", "owner")]
    m["owner_messages"] = len(owner)
    m["owner_minutes"] = active_minutes([_when(t.get("at")) for t in transcript]) if owner else 0.0
    m["sources"]["owner_minutes"] = f"backoffice/data/transcripts/{slug}.jsonl"
    # Caro's review
    actions = _json(data / f"reviews/{slug}.json", [])
    m["review_rounds"] = sum(1 for a in actions if a.get("action") == "review")
    m["caro_comments"] = sum(len(a.get("comments") or []) + (1 if (a.get("body") or "").strip() else 0) for a in actions if a.get("action") == "review")
    draft = _json(data / f"review-drafts/{slug}-definitions.json", {})
    items = (draft.get("items") or {}).values()
    m["definitions_checked"] = sum(1 for i in items if i.get("s") in ("ok", "no"))
    m["definitions_rejected"] = sum(1 for i in items if i.get("s") == "no")
    approvals = [a for a in actions if a.get("action") == "approve"]
    delivery = _json(data / f"delivery/{slug}.json", {})
    m["approved_at"] = approvals[-1].get("at") if approvals else ""
    m["delivered_at"] = delivery.get("at", "")
    row = None
    try:
        from backoffice.files import read_state
        row = read_state(root / "records/state.md").row_for(slug)
    except Exception:
        row = None
    m["state"] = f"{row.get('job')} · {row.get('status')}" if row else ""
    m["reopened"] = bool(row and row.get("status") != "done" and delivery.get("at"))
    m["accepted"] = bool(approvals and delivery.get("at")) and not m["reopened"]
    m["sources"]["accepted"] = f"backoffice/data/reviews/{slug}.json (approve), backoffice/data/delivery/{slug}.json and its row in records/state.md"
    # people's time
    own = (given.get("stores") or {}).get(slug) or {}
    tracked = presence_minutes(root, slug)
    m["caro_minutes"] = float(own["caro_minutes"]) if own.get("caro_minutes") not in (None, "") else float(tracked)
    m["caro_minutes_source"] = "entered by Nicolás" if own.get("caro_minutes") not in (None, "") else ("measured on her review pages" if tracked else "not measured")
    m["nicolas_minutes"] = float(own["nicolas_minutes"]) if own.get("nicolas_minutes") not in (None, "") else None
    m["sources"]["caro_minutes"] = f"backoffice/data/presence/{slug}.jsonl, or backoffice/data/metrics-input.json"
    m["people_cost"] = m["caro_minutes"] * CARO_RATE / 60 + (m["nicolas_minutes"] or 0) * NICO_RATE / 60
    m["total_cost"] = m["model_cost"] + m["people_cost"]
    # money
    price = given.get("price_usd")
    m["price"] = float(price) if price not in (None, "") else None
    m["caro_earns"] = m["price"] * EXPERT_SHARE if m["price"] is not None else None
    m["gochato_keeps"] = m["price"] * (1 - EXPERT_SHARE) - m["model_cost"] - (m["nicolas_minutes"] or 0) * NICO_RATE / 60 if m["price"] is not None else None
    m["worth"] = WORTH
    # the learning loop
    try:
        corrections = (root / "pilot/corrections.md").read_text(encoding="utf-8")
        m["lessons"] = sum(1 for l in corrections.splitlines() if slug in l)
    except OSError:
        m["lessons"] = 0
    m["sources"]["lessons"] = "pilot/corrections.md"
    return m


def compute(root):
    root = Path(root)
    table, given = price_table(root), inputs(root)
    left_out = given.get("exclude") or {}   # stores left out of the measures, each with Nicolás's reason
    slugs = sorted(p.stem for p in (root / "backoffice/data/chat").glob("*.json") if p.stem not in left_out)
    stores = [store_metrics(root, s, table, given) for s in slugs]
    accepted = [s for s in stores if s["accepted"]]
    avg = lambda xs: sum(xs) / len(xs) if xs else None
    summary = {
        "stores": len(stores), "accepted": len(accepted),
        "model_cost_per_accepted": avg([s["model_cost"] for s in accepted]),
        "total_cost_per_accepted": avg([s["total_cost"] for s in accepted]),
        "caro_minutes_per_accepted": avg([s["caro_minutes"] for s in accepted if s["caro_minutes"]]),
        "gates_first_try": sum(s["gates_first_try"] for s in stores), "gates": sum(s["gates"] for s in stores),
        "caro_changes": sum(s["caro_comments"] + s["definitions_rejected"] for s in stores),
        "lessons": sum(s["lessons"] for s in stores),
        "price": given.get("price_usd"), "worth": WORTH, "expert_share": EXPERT_SHARE,
        "all_simulated": all(s["simulated"] for s in stores) if stores else False,
    }
    if summary["price"] not in (None, ""):
        summary["caro_earns"] = float(summary["price"]) * EXPERT_SHARE
    return {"summary": summary, "stores": stores, "given": given}


def money(x):
    return "—" if x is None else f"${x:,.2f}"


def markdown(result):
    s, rows = result["summary"], result["stores"]
    out = ["# Metrics: meta-setup v2", "",
           f"Written {time.strftime('%Y-%m-%d %H:%M')} ET by backoffice/metrics.py from the back office's own files. Measures as decided on 2026-11-27 (decision-log.md); "
           f"Caro at ${CARO_RATE:.0f}/h, Nicolás at ${NICO_RATE:.0f}/h, a plan worth ${WORTH:.0f}, Caro's share {EXPERT_SHARE:.0%} of the price (canvas.md, Economics). "
           "Stores marked simulated are tests: they count here, never as pilot customers.", "",
           "## Summary", "",
           f"- Accepted plans: {s['accepted']} of {s['stores']} stores.",
           f"- Model cost per accepted plan: {money(s['model_cost_per_accepted'])}; with people's time: {money(s['total_cost_per_accepted'])}.",
           f"- Caro's minutes per accepted plan: {'—' if s['caro_minutes_per_accepted'] is None else round(s['caro_minutes_per_accepted'])}.",
           f"- Price per plan: {money(None if s['price'] in (None, '') else float(s['price']))}; Caro earns {money(s.get('caro_earns'))} per plan; a plan's worth: {money(s['worth'])}.",
           f"- Gates passed on the first try: {s['gates_first_try']} of {s['gates']}.",
           f"- Caro's changes: {s['caro_changes']}; lessons filed for her twin: {s['lessons']}.",
           *[f"- Left out: {k}, {v}" for k, v in (result.get("given", {}).get("exclude") or {}).items()], "",
           "## Per store", "",
           "| store | simulated | accepted | runs | model cost | agent min | gates 1st try | owner min | Caro min | Nicolás min | Caro's changes | total cost | Caro earns | worth |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in rows:
        out.append(f"| {m['store']} | {'yes' if m['simulated'] else 'no'} | {'yes' if m['accepted'] else ('reopened' if m['reopened'] else 'no')} | {m['runs']} | {money(m['model_cost'])} | {m['agent_minutes']:.0f} | "
                   f"{m['gates_first_try']}/{m['gates']} | {m['owner_minutes']:.0f} | {m['caro_minutes']:.0f} ({m['caro_minutes_source']}) | "
                   f"{'—' if m['nicolas_minutes'] is None else round(m['nicolas_minutes'])} | {m['caro_comments'] + m['definitions_rejected']} | {money(m['total_cost'])} | {money(m['caro_earns'])} | {money(m['worth'])} |")
    out += ["", "## Where each number comes from", ""]
    for m in rows:
        out.append(f"### {m['store']}")
        out.append("")
        out.append("- Model cost by part: " + ", ".join(f"{k} {money(v)}" for k, v in sorted(m["cost_by_kind"].items())) + ".")
        for key, src in m["sources"].items():
            out.append(f"- {key.replace('_', ' ')}: {src}")
        out.append("")
    return "\n".join(out)


def write(root):
    root = Path(root)
    from backoffice.runtime import atomic
    result = compute(root)
    atomic(root / "records/metrics.md", markdown(result).encode("utf-8"))
    import json as _j
    atomic(root / "records/metrics.json", _j.dumps({"written": time.strftime('%Y-%m-%d %H:%M'), **result}, default=str, indent=1).encode("utf-8"))
    return root / "records/metrics.md"
