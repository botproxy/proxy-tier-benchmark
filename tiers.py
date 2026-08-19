#!/usr/bin/env python3
"""Derive the minimum viable proxy tier per target, and the cost per 1,000
successfully retrieved pages.

This produces the study's primary retrieval asset: a table whose single most
useful column answers "do I need residential proxies for this target, or will
datacenter do?" -- which is the question buyers actually type, and the one a
vendor selling both tiers has no incentive to bias.

TIER RULE
---------
A tier qualifies if its success rate clears `--threshold` (default 0.90). The
cheapest qualifying tier wins, in ascending cost order:

    none < datacenter(1 IP) < datacenter(rotating)
         < anti-detect(1 IP) < anti-detect(rotating) < residential

"none" means the target did not need a proxy at all from a cloud host, and the
report says so. Recommending against the product where the data says so is the
point; a study where the vendor's product always wins is not evidence.

If no tier clears the threshold the target is reported as `none_sufficient`,
with the best observed rate, rather than being quietly dropped.

COST MODEL
----------
Cost per 1,000 successful pages = 1000 x (bytes_per_success / 1e9) x $/GB,
using measured bytes and measured retry amplification. Only the BotProxy arms
are computed here, from real rates. Competitor list prices belong in a
separately labelled *modelled* table -- applying a published $/GB to our
measured bytes says what the workload would cost at their rate IF their pass
rate matched ours, which is a pricing comparison and not a performance claim.
Do not merge the two tables.
"""

import argparse
import json
import os
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))

# Ascending order of cost and capability. Session behaviour is part of the
# ladder, not a footnote: a target that a single pinned datacenter IP can serve
# does not need a rotating pool, and saying so is the point of the table.
ARM_ORDER = ["direct", "dc_sticky", "dc_rotating",
             "ad_sticky", "ad_rotating", "residential"]
TIER_NAME = {
    "direct": "none (no proxy needed)",
    "dc_sticky": "datacenter, single IP",
    "dc_rotating": "datacenter, rotating",
    "ad_sticky": "anti-detect, single IP",
    "ad_rotating": "anti-detect, rotating",
    "residential": "residential",
}
# Effective BotProxy rates. Datacenter is the blended per-GB cost of the
# visible plans (Pro $50/50GB through Bulk $600/1200GB); residential is the
# published extra-GB rate. Both are list prices, no discount assumed.
DEFAULT_RATES = {
    "direct": 0.0,
    "dc_sticky": 1.00,
    "dc_rotating": 1.00,
    "ad_sticky": 1.00,
    "ad_rotating": 1.00,
    "residential": 6.00,
}


def load(run_dir):
    return json.load(open(os.path.join(run_dir, "summary.json")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--threshold", type=float, default=0.90)
    ap.add_argument("--rates", default="", help="JSON overriding $/GB per arm")
    args = ap.parse_args()

    rates = dict(DEFAULT_RATES)
    if args.rates:
        rates.update(json.loads(args.rates))

    rows = load(args.run_dir)
    by_target = defaultdict(dict)
    for r in rows:
        by_target[r["target"]][r["arm"]] = r

    out = []
    for target, arms in sorted(by_target.items()):
        tier = None
        for a in ARM_ORDER:
            r = arms.get(a)
            if r and r["success_rate"] >= args.threshold:
                tier = a
                break
        best = max(arms.values(), key=lambda r: r["success_rate"], default=None)
        rec = {
            "target": target,
            "minimum_viable_tier": TIER_NAME[tier] if tier else "none_sufficient",
            "tier_key": tier or "none_sufficient",
            "best_arm": best["arm"] if best else None,
            "best_success_rate": best["success_rate"] if best else None,
            "arms": {a: {
                "success_rate": arms[a]["success_rate"],
                "requests": arms[a]["requests"],
                "bytes_per_success": arms[a]["bytes_per_success"],
                "p50_ms": arms[a]["p50_ms"],
                "outcomes": arms[a]["outcomes"],
            } for a in ARM_ORDER if a in arms},
        }
        if tier and arms[tier]["bytes_per_success"]:
            gb = arms[tier]["bytes_per_success"] / 1e9
            rec["cost_per_1000_pages_usd"] = round(1000 * gb * rates[tier], 4)
        else:
            rec["cost_per_1000_pages_usd"] = None
        out.append(rec)

    path = os.path.join(args.run_dir, "tiers.json")
    json.dump(out, open(path, "w"), indent=2)

    w = max(len(r["target"]) for r in out) + 1
    hdr = {"direct": "direct", "dc_sticky": "dc-1ip", "dc_rotating": "dc-rot",
           "ad_sticky": "ad-1ip", "ad_rotating": "ad-rot", "residential": "res"}
    print(f"{'target':{w}s} " + " ".join(f"{hdr[a]:>7s}" for a in ARM_ORDER)
          + f"  {'minimum viable tier':24s} {'$/1k pages':>11s}")
    for r in out:
        cells = []
        for a in ARM_ORDER:
            v = r["arms"].get(a)
            cells.append(f"{v['success_rate']:>7.0%}" if v else "      -")
        cost = r["cost_per_1000_pages_usd"]
        print(f"{r['target']:{w}s} " + " ".join(cells) +
              f"  {r['minimum_viable_tier']:24s} "
              + (f"${cost:>10.3f}" if cost is not None else f"{'n/a':>11s}"))

    print(f"\nthreshold: success rate >= {args.threshold:.0%} on the content assertion")
    print(f"rates $/GB: " + ", ".join(f"{k}={v}" for k, v in rates.items() if v))
    print(f"written: {path}")


if __name__ == "__main__":
    main()
