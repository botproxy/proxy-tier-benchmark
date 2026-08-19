# What protects US state public-data portals — direct probe, 2026-08-18

Method: one GET per URL from a clean US datacenter IP (DigitalOcean nyc3), no
proxy, honest `BotProxyBenchmark/1.0` User-Agent, 30 s timeout. 61 candidate
URLs over two rounds. Raw data: `bench/probe_results.csv`, `bench/probe2.csv`.

This is target *reconnaissance*, not the benchmark. One request per URL says
nothing about pass rates. What it establishes is which targets are protected at
all — which is what the dry run got wrong.

## Headline: the dry run's "no proxy needed" was an artefact of fetching homepages

**Only 18 of 50 first-round candidates (36%) returned usable content to a
direct fetch.** The dry run scored 4 of 5 targets "no proxy needed" because it
fetched landing pages. Search endpoints and record pages behave completely
differently.

| Outcome | Count |
|---|---:|
| usable | 18 |
| cloudflare_challenge | 7 |
| imperva_incapsula | 3 |
| connection error / timeout | 8 |
| js_shell_no_content | 3 |
| recaptcha | 2 |
| http_403 (CloudFront) | 2 |
| http_202 + empty body | 2 |
| cloudflare_block | 1 |
| datadome | 1 |
| generic_captcha | 1 |
| bad URL (404, my error) | 2 |

## State business entity registries are the most protected category

Of 22 state business-search portals probed, **only 3 returned usable content**
(Alabama, Rhode Island, Minnesota):

| Protection | States |
|---|---|
| Cloudflare challenge | FL (Sunbiz), CO, NC, IA, GA |
| Cloudflare hard block | UT |
| Imperva / Incapsula | MA, NV |
| DataDome | AK |
| reCAPTCHA | LA |
| CloudFront 403 | AR |
| HTTP 202 + empty body | IN |
| Timeout / connection refused | NE, MO, TN, WI, OK (SSL), OH |
| JS shell, no server-rendered content | HI |
| **Usable direct** | **AL, RI, MN** |

The timeouts deserve attention: NE, MO, TN, WI and OH did not refuse the
connection, they accepted it and never answered (20–30 s). That is the same
signature as the largest customer's traffic against an AWS WAF target — a
tarpit rather than a rejection — and a status-code-only measurement would
record nothing at all.

## Licensing boards are softer than business registries

Usable direct: BACB, CA DCA, TX TDLR, AZ DRE, AL BME, VA DHP.
Protected: Nursys (Imperva), NC REC (HTTP 202 + empty body).

Nursys is the notable one — it is the national nurse licence verification
system and the production logs already show `_Incapsula_Resource` paths against
`boardsofnursing.org`, so Imperva there is confirmed from two independent
directions.

## County property portals are mostly open, but often client-rendered

Usable direct: Broward FL, Dallas TX, Clark NV, King WA, Maricopa AZ.
Unusable: Miami-Dade and Maricopa's `/mcs/` app return a JS shell with no
server-rendered content (19 and 259 characters of text); Cook County IL returns
CloudFront 403; Harris County TX sits behind Cloudflare.

**A JS shell is not a block.** It is a target a plain-fetch harness cannot
measure at all, and it must be excluded rather than scored — the harness would
otherwise record `soft_block` on every request and the report would claim a
block that does not exist. These belong to the Browser API, not the rotating
proxy, and that is worth saying in the report.

## Consequence for the study

The final list is `bench/targets-full.json`: 47 targets, of which **22 return
usable content direct and 25 are blocked, challenged or tarpitted**. That is a
real difficulty ladder — the thing the dry run lacked — and it means the four
arms now have something to discriminate between.

**22 of 47 assertions are verified** against content actually returned by the
probe. The other 25 are on targets that blocked the probe, so their `expect`
string is a considered guess and is flagged `assertion_verified: false`. Any
`soft_block` on those after the full run must be reviewed by hand before it is
reported as a block: a wrong assertion and a real block look identical in the
output, and conflating them would overstate the failure rate.
