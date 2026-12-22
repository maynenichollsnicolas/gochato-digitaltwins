#!/usr/bin/env python3
"""required_roas.py: the arithmetic of stage 3 of meta-setup (skills/required-roas/SKILL.md).

Standard library only, so it runs the same in Claude Cowork and in Codex. It follows the chain and
the cost lines of Caro's ROAS matrix (knowledge/gochato-caro-roas-matrix.md) and is checked against
her spreadsheet by check_against_matrix.py (result in script-check.md).

Usage:
  python3 skills/required-roas/required_roas.py --input <required-roas-input.json> [--csv <required-roas.csv>]

The input is a JSON file:
{
  "store": "cafe-prende",
  "currency": "CLP",
  "ticket": 25000,
  "target_margin": 0.15,
  "costs": [
    {"name": "product", "kind": "amount", "value": 9000, "source": "sources/chat-2026-11-23-intake-4-costs.md"},
    {"name": "courier", "kind": "amount", "value": null, "low": 2500, "high": 4000, "source": "estimate: owner's range"},
    {"name": "platform commission", "kind": "share", "value": 0.02, "source": "sources/chat-2026-11-23-intake-4-costs.md"}
  ],
  "gateway": {"pct": 0.037961, "fixed": 0, "source": "default: Mercado Pago 3.19% + IVA"},
  "budget": 500000,
  "baseline": {"cpm": 6000, "ctr": 0.012, "cr": 0.015, "source": "meta-baseline.md", "period": "last 30 days"},
  "roas_scenarios": [0.5, 1, 3, 6],
  "roas_target": 1
}

- ticket: the average ticket. target_margin: the share of the ticket the owner wants left per sale after ads.
- costs: every cost of one order except the ads. kind "amount" is money per order; kind "share" is a share
  of the ticket. A cost whose value is null needs "low" and "high": the required ROAS is then a range.
- gateway: the payment gateway, a share of the ticket plus a fixed fee per order.
- budget (optional): the monthly Meta budget, for the month's result in each ROAS scenario.
- baseline (optional): CPM, outbound CTR and conversion rate, for the current cost per sale and the levers.
- roas_scenarios (optional): the ROAS levels to show; default 0.5, 1, 3 and 6 (3 always shown, Nicolás 2026-11-25). The required ROAS is always added.
- roas_target (optional): the period's ROAS target once agreed; it is added to the scenarios, labeled.

Since 2026-11-25.2 (Nicolás's review of Bosque Chico): with a baseline, the scenarios include today's ROAS
as a row; with ranged costs, each scenario shows what is left per sale and the month's result at both ends
(worksheet columns low = costs at the high end, high = costs at the low end).
"""
import argparse
import csv
import json
import math
import sys

DEFAULT_SCENARIOS = [0.5, 1, 3, 6]
LABELS = {0.5: "a very bad month", 1: "break-even on ad spend",
          3: "ambitious for a starting store (Caro)",
          6: "6 or more: unrealistic for a starting store (Caro)"}
LEVER_STEP = 0.20  # each lever improved by 20% in the levers table


def cost_amount(cost, ticket, end):
    """Money per order for one cost line; end is 'low' or 'high' for a cost given as a range."""
    value = cost.get("value")
    if value is None:
        value = cost[end]
    return value * ticket if cost.get("kind") == "share" else value


def non_ad_costs(inputs, end, ticket=None):
    """Every cost of one order except the ads, at the low or high end of any range."""
    t = inputs["ticket"] if ticket is None else ticket
    total = sum(cost_amount(c, t, end) for c in inputs.get("costs", []))
    g = inputs.get("gateway") or {}
    return total + g.get("pct", 0) * t + g.get("fixed", 0)


def allowed_cost_per_sale(inputs, end, ticket=None, margin=None):
    t = inputs["ticket"] if ticket is None else ticket
    m = inputs["target_margin"] if margin is None else margin
    return t * (1 - m) - non_ad_costs(inputs, end, t)


def has_range(inputs):
    return any(c.get("value") is None for c in inputs.get("costs", []))


def compute(inputs):
    """All the numbers of stage 3, as a dict. Ends: 'low' = every ranged cost at its low end."""
    t = inputs["ticket"]
    out = {"ticket": t, "target_margin": inputs["target_margin"], "range": has_range(inputs), "ends": {}}
    for end in ("low", "high"):
        nac = non_ad_costs(inputs, end)
        allowed = allowed_cost_per_sale(inputs, end)
        required = t / allowed if allowed > 0 else None
        out["ends"][end] = {
            "non_ad_costs": nac,
            "allowed_cost_per_sale": allowed,
            "required_roas": required,
            "sales_per_1000_in_ads": 1000 * required if required else None,
        }
    # Scenarios and levers use the conservative end: costs at the high end of their range.
    hi = out["ends"]["high"]
    nac_hi = hi["non_ad_costs"]
    required_hi = hi["required_roas"]

    budget = inputs.get("budget")
    labels = {}
    for x in sorted(set(inputs.get("roas_scenarios") or DEFAULT_SCENARIOS) | {3}):
        labels.setdefault(round(x, 6), []).append(LABELS.get(x, "scenario"))
    req = {end: out["ends"][end]["required_roas"] for end in ("low", "high")}
    if req["low"] and req["high"]:
        if out["range"]:
            labels.setdefault(round(req["low"], 6), []).append("required, low end of the range")
            labels.setdefault(round(req["high"], 6), []).append("required, high end of the range")
        else:
            labels.setdefault(round(req["high"], 6), []).append("required")
    if inputs.get("roas_target"):
        labels.setdefault(round(inputs["roas_target"], 6), []).append("target for the period")
    b = inputs.get("baseline")
    has_baseline = bool(b and all(b.get(k) for k in ("cpm", "ctr", "cr")))
    if has_baseline:
        roas_today = t / (b["cpm"] / (1000 * b["ctr"] * b["cr"]))
        labels.setdefault(round(roas_today, 6), []).append("today: your ROAS now, from the baseline")
    nac_lo = out["ends"]["low"]["non_ad_costs"]
    scenarios = []
    for r in sorted(labels):
        ad_cps = t / r
        left = t - nac_hi - ad_cps
        row = {"roas": r, "label": "; ".join(dict.fromkeys(labels[r])), "ad_cost_per_sale": ad_cps,
               "left_per_sale": left, "left_share": left / t}
        if out["range"]:
            row["left_per_sale_best"] = t - nac_lo - ad_cps
        if budget:
            sales = budget * r
            orders = sales / t
            row.update({"sales": sales, "orders": orders, "month_result": orders * left})
            if out["range"]:
                row["month_result_best"] = orders * row["left_per_sale_best"]
        scenarios.append(row)
    out["scenarios"] = scenarios

    if has_baseline:
        conv = 1000 * b["ctr"] * b["cr"]
        cps = b["cpm"] / conv
        roas_now = t / cps
        now = {"conversions_per_1000_impressions": conv, "cost_per_sale": cps, "roas": roas_now,
               "margin_after_ads": 1 - (nac_hi + cps) / t}
        levers = []
        for name in ("ctr", "cr", "ticket"):
            if name == "ticket":
                t2 = t * (1 + LEVER_STEP)
                cps2 = cps
                roas2 = t2 / cps2
                margin2 = 1 - (non_ad_costs(inputs, "high", t2) + cps2) / t2
            else:
                cps2 = cps / (1 + LEVER_STEP)
                roas2 = t / cps2
                margin2 = 1 - (nac_hi + cps2) / t
            levers.append({"lever": name, "step": LEVER_STEP, "cost_per_sale": cps2, "roas": roas2,
                           "margin_after_ads": margin2})
        needed = {}
        if required_hi:
            needed["ctr"] = b["ctr"] * required_hi / roas_now
            needed["cr"] = b["cr"] * required_hi / roas_now
            # Ticket alone: T / cps = T / (T(1-m) - non_ad(T))  =>  T = (cps + amounts + fixed) / (1 - m - shares - pct)
            amounts = sum(cost_amount(c, 0, "high") for c in inputs.get("costs", []) if c.get("kind") != "share")
            shares = sum((c["value"] if c.get("value") is not None else c["high"])
                         for c in inputs.get("costs", []) if c.get("kind") == "share")
            g = inputs.get("gateway") or {}
            denom = 1 - inputs["target_margin"] - shares - g.get("pct", 0)
            needed["ticket"] = (cps + amounts + g.get("fixed", 0)) / denom if denom > 0 else None
        out["now"] = now
        out["levers"] = levers
        out["needed_alone_for_required"] = needed
    return out


def money(x, cur):
    if x is None:
        return "n/a"
    return f"{cur} {x:,.0f}".replace(",", ".") if cur == "CLP" else f"{cur} {x:,.2f}"


def pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def roas(x):
    return "n/a (no ROAS works)" if x is None else f"{x:.2f}"


def report(inputs, out):
    cur = inputs.get("currency", "CLP")
    lo, hi = out["ends"]["low"], out["ends"]["high"]
    lines = [f"# Required ROAS: {inputs.get('store', '')}", ""]
    if out["range"]:
        lines += [
            f"- Allowed cost per sale: {money(hi['allowed_cost_per_sale'], cur)} to {money(lo['allowed_cost_per_sale'], cur)}",
            f"- Required ROAS: {roas(lo['required_roas'])} to {roas(hi['required_roas'])} (a range: some costs are estimates)",
            f"- For every {money(1000, cur)} in ads: {money(lo['sales_per_1000_in_ads'], cur)} to {money(hi['sales_per_1000_in_ads'], cur)} in sales",
        ]
    else:
        lines += [
            f"- Allowed cost per sale: {money(hi['allowed_cost_per_sale'], cur)}",
            f"- Required ROAS: {roas(hi['required_roas'])}",
            f"- For every {money(1000, cur)} in ads: {money(hi['sales_per_1000_in_ads'], cur)} in sales",
        ]
    if hi["required_roas"] is None:
        lines.append("- NO ROAS WORKS: the costs of an order plus the margin wanted take the whole ticket or more.")
    lines += ["", "## ROAS scenarios" + (" (with ranged costs: costs at the high end, then at the low end)" if out["range"] else ""), ""]
    head = "| ROAS | What it is | Ad cost per sale | Left per sale after ads | Left, share of ticket |"
    sep = "|---|---|---|---|---|"
    if inputs.get("budget"):
        head += " Sales with the budget | Orders | Month's result |"
        sep += "---|---|---|"
    lines += [head, sep]
    for s in out["scenarios"]:
        left_txt = money(s['left_per_sale'], cur)
        if "left_per_sale_best" in s:
            left_txt += f" to {money(s['left_per_sale_best'], cur)}"
        row = f"| {s['roas']:.2f} | {s['label']} | {money(s['ad_cost_per_sale'], cur)} | {left_txt} | {pct(s['left_share'])} |"
        if "sales" in s:
            month_txt = money(s['month_result'], cur)
            if "month_result_best" in s:
                month_txt += f" to {money(s['month_result_best'], cur)}"
            row += f" {money(s['sales'], cur)} | {s['orders']:.0f} | {month_txt} |"
        lines.append(row)
    if "now" in out:
        n = out["now"]
        lines += ["", "## Today, from the baseline", "",
                  f"- Cost per sale: {money(n['cost_per_sale'], cur)}; ROAS: {roas(n['roas'])}; margin after ads: {pct(n['margin_after_ads'])}",
                  "", f"## Levers (each improved by {int(LEVER_STEP * 100)}%)", "",
                  "| Lever | Cost per sale | ROAS | Margin after ads | Needed alone to reach the required ROAS |",
                  "|---|---|---|---|---|"]
        need = out.get("needed_alone_for_required", {})
        b = inputs["baseline"]
        for lv in out["levers"]:
            name = lv["lever"]
            if name == "ticket":
                label, now_v, need_v = "Average ticket (the offer)", money(inputs["ticket"], cur), money(need.get("ticket"), cur)
            elif name == "ctr":
                label, now_v, need_v = "Outbound CTR (the ads)", pct(b["ctr"]), pct(need.get("ctr"))
            else:
                label, now_v, need_v = "Conversion rate (the store)", pct(b["cr"]), pct(need.get("cr"))
            lines.append(f"| {label}, now {now_v} | {money(lv['cost_per_sale'], cur)} | {roas(lv['roas'])} | {pct(lv['margin_after_ads'])} | {need_v} |")
    else:
        lines += ["", "## Levers", "", "No baseline CPM, CTR and conversion rate yet: the levers wait for the day 14 baseline."]
    return "\n".join(lines)


def worksheet_rows(inputs, out):
    rows = [["section", "variable", "kind", "value", "low", "high", "source", "feeds"]]
    rows.append(["inputs", "ticket", "input", inputs["ticket"], "", "", inputs.get("ticket_source", ""), "every cost given as a share; ROAS"])
    for c in inputs.get("costs", []):
        rows.append(["inputs", f"{c['name']} ({c.get('kind', 'amount')})", "input",
                     "" if c.get("value") is None else c["value"], c.get("low", ""), c.get("high", ""),
                     c.get("source", ""), "costs of an order"])
    g = inputs.get("gateway") or {}
    rows.append(["inputs", "payment gateway (share + fixed)", "input", f"{g.get('pct', 0)} + {g.get('fixed', 0)}", "", "",
                 g.get("source", ""), "costs of an order"])
    rows.append(["inputs", "margin wanted after ads (share of ticket)", "input", inputs["target_margin"], "", "",
                 inputs.get("target_margin_source", ""), "allowed cost per sale"])
    lo, hi = out["ends"]["low"], out["ends"]["high"]
    r6 = lambda x: "" if x is None else round(x, 6)
    rows.append(["result", "costs of an order without ads", "calculated", "", r6(lo["non_ad_costs"]), r6(hi["non_ad_costs"]), "script", "allowed cost per sale"])
    rows.append(["result", "allowed cost per sale", "calculated", "", r6(hi["allowed_cost_per_sale"]), r6(lo["allowed_cost_per_sale"]), "script", "required ROAS"])
    rows.append(["result", "required ROAS", "calculated", "", r6(lo["required_roas"]), r6(hi["required_roas"]), "script", "ROAS target"])
    for s in out["scenarios"]:
        lo_hi = (r6(s["left_per_sale"]), r6(s["left_per_sale_best"])) if "left_per_sale_best" in s else ("", "")
        rows.append(["scenario", f"ROAS {s['roas']:.2f} ({s['label']}): left per sale after ads", "calculated", r6(s["left_per_sale"]), *lo_hi, "script", "what each ROAS means"])
        if "month_result" in s:
            lo_hi = (r6(s["month_result"]), r6(s["month_result_best"])) if "month_result_best" in s else ("", "")
            rows.append(["scenario", f"ROAS {s['roas']:.2f} ({s['label']}): month's result with the budget", "calculated", r6(s["month_result"]), *lo_hi, "script", "what each ROAS means"])
    if "now" in out:
        rows.append(["today", "cost per sale from the baseline", "calculated", r6(out["now"]["cost_per_sale"]), "", "", "script", "levers"])
        rows.append(["today", "ROAS from the baseline", "calculated", r6(out["now"]["roas"]), "", "", "script", "levers"])
        for k, v in out.get("needed_alone_for_required", {}).items():
            rows.append(["levers", f"{k} needed alone for the required ROAS", "calculated", r6(v), "", "", "script", "weakest lever"])
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", required=True)
    ap.add_argument("--csv")
    a = ap.parse_args(argv)
    with open(a.input, encoding="utf-8") as f:
        inputs = json.load(f)
    for c in inputs.get("costs", []):
        if c.get("value") is None and ("low" not in c or "high" not in c):
            sys.exit(f"Cost '{c.get('name')}' has no value and no low/high range.")
    out = compute(inputs)
    print(report(inputs, out))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(worksheet_rows(inputs, out))
        print(f"\nWorksheet written: {a.csv}")


if __name__ == "__main__":
    main()
