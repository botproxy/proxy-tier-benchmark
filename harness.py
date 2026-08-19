#!/usr/bin/env python3
"""BotProxy reference study — measurement harness.

Measures what class of proxy a given public web target actually requires, by
running the same request pattern through four arms that differ in exactly one
variable at a time:

    direct         no proxy, straight from the benchmark host
    dc_plain       rotating datacenter IP, Anti-Detect off
    dc_antidetect  same pool, browser TLS/HTTP2 fingerprinting on
    residential    residential exit pool

Design notes that matter for reading the results:

* **Arms are interleaved, not run in sequence.** Round 1 hits a target through
  every arm before round 2 begins. Anti-bot behaviour drifts by hour and by
  load; running arms back to back would confound the arm with the clock, which
  is the single most common defect in published proxy benchmarks.

* **Success is a content assertion, not HTTP 200.** Every target carries a
  regex that must appear in the body. A 200 that fails it is recorded as
  `soft_block` -- silently degraded or poisoned content is the failure mode
  that a status-code-only benchmark misses entirely, and on several targets it
  is the *dominant* failure mode.

* **Byte counts are recorded per response**, because cost per 1,000 successful
  pages is the headline metric and it is driven as much by page weight and
  retry amplification as by the per-GB rate.

* **The Anti-Detect arm cannot verify TLS.** The proxy terminates TLS with a
  self-signed certificate in order to re-originate the handshake with a
  browser fingerprint, so `verify=False` is required on that arm and only that
  arm. This is a real property of the product, not a harness shortcut, and it
  is recorded per request in the `tls_verified` column so the report can state
  it plainly.

Compliance: run `compliance.py` first. It resolves robots.txt for every target
and writes the allow/deny decision into the target file; this harness refuses
to run a target that has not been gated, and re-checks robots.txt at runtime.
"""

import argparse
import csv
import json
import os
import random
import re
import sys
import time
import urllib.robotparser
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
import urllib3

from compliance import fetch_robots

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HERE = os.path.dirname(os.path.abspath(__file__))

# Contactable identification. §2 of the brief: identify the traffic honestly.
USER_AGENT = ("BotProxyBenchmark/1.0 (+https://botproxy.net/benchmark; "
              "benchmark@botproxy.net)")
CONTACT_EMAIL = "benchmark@botproxy.net"
CONTACT_URL = "https://botproxy.net/benchmark"

# Markers that identify an interstitial or challenge rather than the page.
# Ordered: the first match wins, so vendor-specific markers precede generic ones.
CHALLENGE_SIGNATURES = [
    ("cloudflare_challenge", re.compile(
        r"cdn-cgi/challenge-platform|__cf_chl_|Just a moment\.\.\.|"
        r"Checking your browser before accessing", re.I)),
    ("cloudflare_block", re.compile(r"Sorry, you have been blocked|Cloudflare Ray ID", re.I)),
    ("datadome", re.compile(r"captcha-delivery\.com|datadome", re.I)),
    ("perimeterx", re.compile(r"px-captcha|/_px/|perimeterx", re.I)),
    ("imperva_incapsula", re.compile(r"Incapsula incident ID|_Incapsula_Resource", re.I)),
    ("akamai", re.compile(r"Reference #\d+\.\w+|akamai.*reference", re.I)),
    ("recaptcha", re.compile(r"g-recaptcha|recaptcha/api\.js", re.I)),
    ("hcaptcha", re.compile(r"hcaptcha\.com/1/api\.js|h-captcha", re.I)),
    ("queue_it", re.compile(r"queue-it\.net", re.I)),
    ("generic_captcha", re.compile(r"captcha", re.I)),
    ("generic_denied", re.compile(
        r"Access Denied|Access to this page has been denied|"
        r"You don't have permission to access|Request unsuccessful", re.I)),
]


def now():
    return datetime.now(timezone.utc)


def proxy_url(cfg, cred, country=None, sid=None):
    """Build the proxy login: `login+<country-or-location>+<session-id>`.

    The session id is the whole rotating-proxy story and is easy to get wrong.
    Per the product docs: every request uses a session, and with no session id
    supplied a *default* session is used -- one session, therefore one exit IP,
    held until it expires. IP rotation happens when the session changes, so
    "to force an IP change, just modify the session ID".

    An earlier version of this harness omitted the session id entirely and so
    ran every datacenter arm on a single pinned exit IP for a 76-minute run,
    while a real customer rotates constantly. That made `direct` and `dc_plain`
    produce identical results by construction and hid the product's actual
    value. Session behaviour is now an explicit arm dimension, not an accident.

    A blank middle field is required when a session id is given without a
    location (`login++SESSIONID`), or the id would be parsed as a country.
    """
    parts = [cred["login"]]
    if country or sid:
        parts.append(country or "")
    if sid:
        parts.append(sid)
    return (f"http://{'+'.join(parts)}:{cred['password']}@"
            f"{cfg['proxy_host']}:{cfg['proxy_port']}")


# Arm definitions. `session` selects how the exit IP behaves:
#   "sticky"   one fixed session id for the whole run -> ONE exit IP throughout.
#              This is what a naive integration gets, and it is the arm that
#              exposes per-IP rate and volume limits: all load lands on one IP.
#   "rotate"   a fresh random session id per request -> a new exit IP per
#              request, which is what a high-volume scraper actually does.
# The delta between those two arms IS the rotating-proxy value proposition.
# Measuring only one of them cannot show what rotation buys, which is why the
# first full run found the datacenter arms indistinguishable from `direct`.
ARM_SPECS = {
    "direct":        {"cred": None,         "verify": True,  "session": None},
    "dc_sticky":     {"cred": "plain",      "verify": True,  "session": "sticky"},
    "dc_rotating":   {"cred": "plain",      "verify": True,  "session": "rotate"},
    "ad_sticky":     {"cred": "antidetect", "verify": False, "session": "sticky"},
    "ad_rotating":   {"cred": "antidetect", "verify": False, "session": "rotate"},
    "residential":   {"cred": "antidetect", "verify": False, "session": "rotate",
                      "country_key": "res_selector"},
}


def build_arms(cfg, only=None):
    """Arm definitions. `verify` is False only where the product requires it."""
    arms = {}
    for name, spec in ARM_SPECS.items():
        if only and name not in only:
            continue
        arms[name] = {
            "cred": cfg["credentials"][spec["cred"]] if spec["cred"] else None,
            "verify": spec["verify"],
            "session": spec["session"],
            "country": cfg.get(spec["country_key"]) if spec.get("country_key") else None,
            # one fixed id per arm per run, so the sticky arms genuinely hold
            # one IP rather than drifting between targets
            "sticky_id": f"stk{abs(hash(name)) % 100000}",
        }
    return arms


def arm_proxies(cfg, arm):
    """Resolve an arm to a proxies dict, generating a fresh session id per call
    for rotating arms. Must be called per request, not once per run."""
    if arm["cred"] is None:
        return None
    if arm["session"] == "rotate":
        sid = "r%d" % random.randrange(10 ** 9)
    elif arm["session"] == "sticky":
        sid = arm["sticky_id"]
    else:
        sid = None
    u = proxy_url(cfg, arm["cred"], arm.get("country"), sid)
    return {"http": u, "https": u}


def classify(resp, body, target):
    """Return (outcome, detail). Outcome is the study's unit of analysis."""
    if resp is None:
        return "error", "transport"
    sc = resp.status_code
    if sc == 403:
        return "blocked", "http_403"
    if sc == 429:
        return "rate_limited", "http_429"
    if sc in (401, 407):
        return "auth_required", f"http_{sc}"
    if 500 <= sc < 600:
        return "server_error", f"http_{sc}"
    for name, rx in CHALLENGE_SIGNATURES:
        if rx.search(body):
            return "challenge", name
    # A 2xx with an empty body is a soft block, not a success and not a
    # curiosity. ncrec.gov answers 202 with zero bytes to every datacenter arm
    # while serving a reCAPTCHA to residential -- filed as "other_status" this
    # would read as a harness quirk instead of the block it is. Some WAFs use
    # 202 exactly this way: accepted, never served.
    if 200 <= sc < 300 and not body.strip():
        return "soft_block", f"empty_body_http_{sc}"
    if sc != 200:
        return "other_status", f"http_{sc}"
    if not re.search(target["expect"], body, re.I | re.S):
        # 200, no challenge marker, but the page is not what was asked for.
        return "soft_block", "content_assertion_failed"
    return "success", ""


def exit_ip(session, cfg, arm, timeout):
    """Best-effort exit address, so geo-consistency can be checked later."""
    try:
        r = session.get("https://api.ipify.org?format=json",
                        proxies=arm_proxies(cfg, arm), verify=arm["verify"],
                        timeout=timeout)
        return r.json().get("ip", "")
    except Exception:
        return ""


def robots_ok(target, cache):
    """Runtime robots.txt re-check, guarding against the file changing between
    the compliance gate and the run. Uses compliance.fetch_robots so both make
    exactly the same request -- see the note there about RobotFileParser.read()."""
    u = urlparse(target["url"])
    root = f"{u.scheme}://{u.netloc}/robots.txt"
    if root not in cache:
        text, how = fetch_robots(root)
        if text is None:
            cache[root] = None
        else:
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(text.splitlines())
            cache[root] = rp
    rp = cache[root]
    if rp is None:
        # Could not read the policy at run time. The gate already cleared this
        # target, so treat it as a transient failure and note it rather than
        # either skipping silently or pretending we re-verified.
        return True, "robots_recheck_failed"
    return rp.can_fetch(USER_AGENT, target["url"]), ""


def run(cfg, targets, arms, rounds, outdir, delay):
    os.makedirs(outdir, exist_ok=True)
    raw_path = os.path.join(outdir, "raw.csv")
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    # The MITM path treats User-Agent as a *protected* header
    # (`fingerprint.go:231`): it always substitutes the browser profile's UA and
    # discards the client's. So on the dc_antidetect and residential arms our
    # contactable UA is replaced by a Chrome one, and those requests would carry
    # no way for a site operator to reach us -- which would quietly break the
    # honest-identification rule in §2 on half the study.
    #
    # Only user-agent and sec-ch-ua* are protected; every other client header is
    # appended intact. These two therefore survive on all four arms and keep the
    # traffic contactable even where the UA is necessarily spoofed.
    session.headers["From"] = CONTACT_EMAIL
    session.headers["X-Benchmark-Contact"] = CONTACT_URL
    robots_cache = {}
    timeout = cfg.get("timeout", 30)

    ips = {}
    for name, arm in arms.items():
        ips[name] = exit_ip(session, cfg, arm, timeout)
        print(f"  arm {name:14s} session={str(arm['session']):7s} "
              f"first exit ip {ips[name] or '(unknown)'}")

    with open(raw_path, "w", newline="") as fh:
        w = csv.writer(fh)
        # exit_ip is read from the proxy's X-Proxy-Ip response header where it
        # is emitted, so rotation can be verified from the data rather than
        # assumed. Residential exits do not emit it (the pool rotates its own
        # addresses), so that column is expected to be blank on that arm.
        w.writerow(["ts", "target", "group", "arm", "round", "status", "outcome",
                    "detail", "bytes", "elapsed_ms", "tls_verified", "exit_ip",
                    "session_mode", "error"])

        for rnd in range(1, rounds + 1):
            for t in targets:
                allowed, note = robots_ok(t, robots_cache)
                if not allowed:
                    print(f"  SKIP {t['id']}: robots.txt disallows at runtime")
                    continue
                for name, arm in arms.items():
                    t0 = time.time()
                    resp = body = None
                    err = ""
                    try:
                        # per-request: a rotating arm gets a fresh session id
                        # here, which is what actually changes the exit IP
                        resp = session.get(t["url"], proxies=arm_proxies(cfg, arm),
                                           verify=arm["verify"], timeout=timeout,
                                           allow_redirects=True)
                        body = resp.text
                    except Exception as e:
                        err = f"{type(e).__name__}: {e}"[:200]
                    ms = int((time.time() - t0) * 1000)
                    outcome, detail = classify(resp, body or "", t)
                    seen_ip = ""
                    if resp is not None:
                        seen_ip = resp.headers.get("X-Proxy-Ip", "")
                    w.writerow([
                        now().isoformat(), t["id"], t.get("group", ""), name, rnd,
                        resp.status_code if resp is not None else "",
                        outcome, detail or note,
                        len(resp.content) if resp is not None else 0,
                        ms, arm["verify"], seen_ip or ips.get(name, ""),
                        arm["session"] or "none", err,
                    ])
                    fh.flush()
                    # Politeness: never faster than the harness floor, and never
                    # faster than the target's own robots.txt Crawl-delay.
                    d = max(delay, float(t.get("crawl_delay") or 0))
                    time.sleep(d + random.uniform(0, d * 0.5))
            print(f"  round {rnd}/{rounds} done", flush=True)
    return raw_path


def summarise(raw_path, outdir):
    rows = list(csv.DictReader(open(raw_path)))
    agg = {}
    for r in rows:
        k = (r["target"], r["arm"])
        a = agg.setdefault(k, {"n": 0, "success": 0, "bytes": 0, "ms": [],
                               "outcomes": {}})
        a["n"] += 1
        a["outcomes"][r["outcome"]] = a["outcomes"].get(r["outcome"], 0) + 1
        if r["outcome"] == "success":
            a["success"] += 1
            a["bytes"] += int(r["bytes"] or 0)
        a["ms"].append(int(r["elapsed_ms"] or 0))

    out = []
    for (target, arm), a in sorted(agg.items()):
        ms = sorted(a["ms"])
        out.append({
            "target": target, "arm": arm, "requests": a["n"],
            "successes": a["success"],
            "success_rate": round(a["success"] / a["n"], 4) if a["n"] else 0,
            "bytes_per_success": round(a["bytes"] / a["success"], 1) if a["success"] else None,
            "p50_ms": ms[len(ms) // 2] if ms else None,
            "p95_ms": ms[min(int(len(ms) * 0.95), len(ms) - 1)] if ms else None,
            "outcomes": a["outcomes"],
        })
    path = os.path.join(outdir, "summary.json")
    json.dump(out, open(path, "w"), indent=2)

    print(f"\n{'target':28s} {'arm':14s} {'n':>4s} {'success':>8s} {'B/ok':>9s} {'p50':>7s}  outcomes")
    for r in out:
        print(f"{r['target']:28s} {r['arm']:14s} {r['requests']:>4d} "
              f"{r['success_rate']:>7.1%} "
              f"{(r['bytes_per_success'] or 0):>9,.0f} {(r['p50_ms'] or 0):>6d}ms  "
              + ", ".join(f"{k}={v}" for k, v in sorted(r["outcomes"].items())))
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--targets", default=os.path.join(HERE, "targets.json"))
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--delay", type=float, default=2.0,
                    help="minimum seconds between requests (politeness floor)")
    ap.add_argument("--arms", default="", help="comma-separated subset of arms")
    ap.add_argument("--group", default="", help="only targets in this group")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    cfg = json.load(open(args.config))
    # Entries without an `id` are documentation blocks in the target file
    # (the full list carries its weighting rationale inline, so the reasoning
    # travels with the data rather than living only in a commit message).
    targets = [t for t in json.load(open(args.targets)) if "id" in t]
    if args.group:
        targets = [t for t in targets if t.get("group") == args.group]

    # A target that has never been through compliance.py is a hard stop: we do
    # not know its crawl policy. A target that *was* checked and came back
    # disallowed or unreachable is dropped and reported -- §2 requires the
    # exclusions to be published alongside the results, not silently omitted.
    unchecked = [t["id"] for t in targets if "robots" not in t]
    if unchecked:
        sys.exit(f"refusing to run: never gated by compliance.py: {', '.join(unchecked)}")
    excluded = [(t["id"], t["robots"], t.get("note", "")) for t in targets
                if t["robots"] != "allowed"]
    targets = [t for t in targets if t["robots"] == "allowed"]
    if excluded:
        print("excluded by compliance gate (reported, not hidden):")
        for tid, why, note in excluded:
            print(f"  - {tid}: {why} -- {note}")
    if not targets:
        sys.exit("no targets left after the compliance gate")

    arms = build_arms(cfg, args.arms.split(",") if args.arms else None)
    outdir = args.out or os.path.join(HERE, "results",
                                      now().strftime("run-%Y%m%dT%H%M%SZ"))
    os.makedirs(outdir, exist_ok=True)
    json.dump([{"id": t, "robots": w, "note": n} for t, w, n in excluded],
              open(os.path.join(outdir, "excluded.json"), "w"), indent=2)
    print(f"targets {len(targets)}  arms {list(arms)}  rounds {args.rounds}  -> {outdir}")
    raw = run(cfg, targets, arms, args.rounds, outdir, args.delay)
    summarise(raw, outdir)
    print(f"\nraw: {raw}")


if __name__ == "__main__":
    main()
