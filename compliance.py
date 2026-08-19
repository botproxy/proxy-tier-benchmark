#!/usr/bin/env python3
"""Compliance gate. Must be run before harness.py, which refuses ungated targets.

For every candidate target this resolves robots.txt and records, in the target
file itself:

    robots        allowed | disallowed | unreachable
    crawl_delay   seconds requested by robots.txt, if any
    robots_url    what was actually fetched

Targets marked `disallowed` stay in the file rather than being deleted, so the
published report can list what was excluded and why -- an exclusion list is
evidence of a careful method, and silently dropping targets is exactly what
makes vendor benchmarks untrustworthy.

Two rules encoded here that the brief requires (§2):

* An unreachable robots.txt is NOT permission. It is recorded as `unreachable`
  and left out of the run until a human decides.
* A target whose robots.txt asks for a crawl delay longer than the harness
  floor gets that delay applied; the harness never goes faster than the site
  asks.

The `official_api` field is maintained by hand and is not a compliance gate --
it drives the report's standing recommendation to use an official bulk download
or API where one exists, which costs nothing and is the honest advice.
"""

import argparse
import json
import os
import socket
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
USER_AGENT = ("BotProxyBenchmark/1.0 (+https://botproxy.net/benchmark; "
              "benchmark@botproxy.net)")


# Some sites refuse an unfamiliar User-Agent outright -- several US state
# registries answer 403 to the benchmark UA even for /robots.txt. robots.txt is
# a *published policy document*, not protected content, so when the honest UA
# is refused we re-read it with an ordinary browser UA and then obey whatever
# it says. Which UA obtained the file is recorded, because a site that will not
# serve its own crawl policy to a self-identifying crawler is a finding worth
# reporting. If neither UA can read it, the target is `unreachable` and is not
# run -- an unreadable robots.txt is never treated as permission.
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _fetch(url, ua, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_robots(robots_url, timeout=20):
    """Shared by the harness's runtime re-check so both use identical rules.

    Returns (text, how): text is None when the file could not be read at all,
    and "" when the site has no robots.txt (which permits crawling).

    Do NOT replace this with RobotFileParser.read(): it fetches with Python's
    default User-Agent, and several targets here answer 403 to that. On a 403
    RobotFileParser sets disallow_all, so the harness silently skipped targets
    the compliance gate had already cleared -- the failure looked like a policy
    decision when it was really a fingerprint block on the robots fetch itself.
    """
    for ua, label in ((USER_AGENT, "benchmark_ua"), (BROWSER_UA, "browser_ua")):
        try:
            return _fetch(robots_url, ua, timeout), label
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return "", label
        except (urllib.error.URLError, socket.timeout, OSError):
            pass
    return None, None


def check(target, timeout=20):
    u = urlparse(target["url"])
    robots_url = f"{u.scheme}://{u.netloc}/robots.txt"
    text = None
    fetched_as = "benchmark_ua"
    notes = []
    for ua, label in ((USER_AGENT, "benchmark_ua"), (BROWSER_UA, "browser_ua")):
        try:
            text = _fetch(robots_url, ua, timeout)
            fetched_as = label
            break
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return {"robots": "allowed", "robots_url": robots_url,
                        "crawl_delay": None, "robots_fetched_as": label,
                        "note": f"no robots.txt (HTTP {e.code})"}
            notes.append(f"{label}:HTTP {e.code}")
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            notes.append(f"{label}:{str(e)[:60]}")

    if text is None:
        return {"robots": "unreachable", "robots_url": robots_url,
                "crawl_delay": None, "robots_fetched_as": None,
                "note": "; ".join(notes)}

    rp = urllib.robotparser.RobotFileParser()
    rp.parse(text.splitlines())
    allowed = rp.can_fetch(USER_AGENT, target["url"])
    try:
        delay = rp.crawl_delay(USER_AGENT)
    except Exception:
        delay = None
    return {"robots": "allowed" if allowed else "disallowed",
            "robots_url": robots_url,
            "crawl_delay": delay,
            "robots_fetched_as": fetched_as,
            "note": (f"robots.txt {len(text)} bytes via {fetched_as}"
                     + (f" (after {'; '.join(notes)})" if notes else ""))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets", default=os.path.join(HERE, "targets.json"))
    ap.add_argument("--write", action="store_true", help="update the target file in place")
    args = ap.parse_args()

    targets = json.load(open(args.targets))
    counts = {}
    for t in targets:
        if "id" not in t:      # documentation block, see harness.main()
            continue
        res = check(t)
        t.update(res)
        counts[res["robots"]] = counts.get(res["robots"], 0) + 1
        flag = {"allowed": "ok  ", "disallowed": "DENY", "unreachable": "??  "}[res["robots"]]
        api = "  [official API exists]" if t.get("official_api") else ""
        delay = f"  crawl-delay={res['crawl_delay']}" if res["crawl_delay"] else ""
        print(f"{flag} {t['id']:32s} {res['note']}{delay}{api}")

    print("\n" + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if args.write:
        json.dump(targets, open(args.targets, "w"), indent=2)
        print(f"updated {args.targets}")
    else:
        print("(dry run -- pass --write to record the decisions)")


if __name__ == "__main__":
    main()
