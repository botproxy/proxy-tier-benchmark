#!/usr/bin/env python3
"""Probe candidate URLs and report what actually comes back.

Resolving a deep URL by hand is guesswork; this makes it evidence. For each
candidate it records status, size, latency, the <title>, and whether the body
carries a challenge signature or looks like an empty JS shell. That is enough
to decide three things per target: is the URL real, is it a data page or a
client-side app that returns no content to a plain fetch, and what string can
serve as the content assertion.

Run this from the benchmark host, not a workstation: the dry run showed exit
geography changing the answer for 2 of 3 US state sites.

Probes with the `direct` arm by default. A target that fails direct but is
reachable through a proxy arm is not a broken URL -- it is a finding, so
failures here are worth re-probing with --proxy before being dropped.
"""
import argparse, csv, json, os, re, sys, time
import requests, urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import CHALLENGE_SIGNATURES, USER_AGENT, proxy_url

HERE = os.path.dirname(os.path.abspath(__file__))
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
# Text visible to a plain fetch. A near-empty result on a 200 means the page is
# a client-side app and the harness would score every request soft_block.
TAGS = re.compile(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>|<[^>]+>")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", default=os.path.join(HERE, "candidates.txt"))
    ap.add_argument("--out", default=os.path.join(HERE, "probe_results.csv"))
    ap.add_argument("--proxy", default="", help="config.json arm: plain|antidetect")
    ap.add_argument("--delay", type=float, default=1.5)
    args = ap.parse_args()

    proxies, verify = None, True
    if args.proxy:
        cfg = json.load(open(os.path.join(HERE, "config.json")))
        u = proxy_url(cfg, cfg["credentials"][args.proxy])
        proxies, verify = {"http": u, "https": u}, args.proxy != "antidetect"

    rows = []
    for line in open(args.candidates):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tid, url, group = line.split("|", 2)
        t0 = time.time()
        st = body = ""
        err = ""
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30,
                             proxies=proxies, verify=verify, allow_redirects=True)
            st, body = r.status_code, r.text
        except Exception as e:
            err = f"{type(e).__name__}"
        ms = int((time.time() - t0) * 1000)
        title = ""
        m = TITLE.search(body or "")
        if m:
            title = " ".join(m.group(1).split())[:70]
        text = " ".join(TAGS.sub(" ", body or "").split())
        chal = next((n for n, rx in CHALLENGE_SIGNATURES if rx.search(body or "")), "")
        rows.append({"id": tid, "group": group, "url": url, "status": st,
                     "bytes": len(body or ""), "text_chars": len(text), "ms": ms,
                     "title": title, "challenge": chal, "error": err,
                     "text_head": text[:110]})
        flag = "OK " if st == 200 and not chal and len(text) > 400 else "-- "
        print(f"{flag}{tid:26s} {str(st):>4s} {len(body or ''):>8,}b text={len(text):>7,} "
              f"{ms:>6}ms {chal or title[:44]}{err}")
        time.sleep(args.delay)

    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    ok = [r for r in rows if r["status"] == 200 and not r["challenge"] and r["text_chars"] > 400]
    print(f"\nusable: {len(ok)}/{len(rows)}   -> {args.out}")


if __name__ == "__main__":
    main()
