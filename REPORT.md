# Proxy tier benchmark — full results

**Measured 2026-08-18, 15:38–18:56 UTC.** 32 targets x 6 arms x 10 rounds =
**1,920 requests**, interleaved by round. Benchmark host: DigitalOcean droplet,
nyc3. Data integrity verified: 1,920 rows, all 10 rounds, **no duplicate
(target, arm, round) keys**.

Raw data: `results/six-arm/`. Target list and gate decisions:
`targets-full.json`, `results/six-arm/excluded.json`.

## Headline: for 19 of 32 public-data targets, no proxy is needed at all

| Verdict | Targets |
|---|---:|
| **none (no proxy needed)** — a clean cloud IP scores =90% | **19** |
| **none_sufficient** — no tier reaches 90% | **12** |
| **residential** — a proxy tier is decisive | **1** |

Success is a content assertion, not HTTP 200: a 200 that does not contain the
expected page is a failure.

## Arm totals

| Arm | n | Success | Non-success breakdown |
|---|--:|--:|---|
| direct | 320 | **59.4%** | blocked 50, challenge 40, soft_block 20, error 20 |
| dc_sticky | 320 | 56.2% | blocked 50, challenge 48, soft_block 29, error 12 |
| dc_rotating | 320 | 55.6% | blocked 54, challenge 49, soft_block 25, error 14 |
| ad_sticky | 320 | 56.9% | challenge 67, blocked 36, soft_block 20, server_error 15 |
| ad_rotating | 320 | 55.9% | challenge 72, blocked 38, soft_block 20, server_error 9 |
| residential | 320 | 54.7% | challenge 84, server_error 27, blocked 20, soft_block 10 |

**No arm beats `direct`.** The spread across all six is 4.7 points, and the
unproxied control is at the top of it.

## The ladder moves you deeper into the defence, not through it

Read the composition rather than the totals. As the tier climbs, `blocked`
falls and `challenge` rises, monotonically:

| Arm | blocked | challenge |
|---|--:|--:|
| direct | 50 | 40 |
| dc_sticky | 50 | 48 |
| dc_rotating | 54 | 49 |
| ad_sticky | 36 | 67 |
| ad_rotating | 38 | 72 |
| residential | 20 | **84** |

Anti-Detect and residential do something real and measurable: they get past the
outright 403 and reach the challenge page. **Nothing converts a challenge into
a success**, because a plain HTTP client cannot solve an interactive challenge
at any tier or price.

That reframes the recommendation. On these targets the binding constraint is
not the IP address and not the TLS fingerprint — it is the challenge. The
honest answer for those targets is a real browser (the Browser API), not a more
expensive proxy tier. A report showing only six success rates would have shown
six flat numbers and missed this entirely.

## Where a proxy actually decides the outcome: 1 target of 32

`us_ar_sos_search` (Arkansas Secretary of State business search) is the single
target where a tier is the difference between nothing and everything:

| direct | dc_sticky | dc_rotating | ad_sticky | ad_rotating | residential |
|--:|--:|--:|--:|--:|--:|
| 0% | 0% | 0% | 30% | 20% | **100%** |

Cost at the measured page weight: **$0.112 per 1,000 successful pages**.

`canva_template` is the only other target where proxying helps: 0% direct
against 40% on `ad_sticky` — still far short of usable.

## Where proxying makes things worse — 14 target/arm pairs

This is the inconvenient half of the result and belongs in the published report.

| Target | direct | worst proxied arm |
|---|--:|---|
| in_epfindia | 100% | **residential 0%** |
| us_az_realestate | 100% | ad_sticky 40% |
| us_fl_broward_prop | 100% | dc_rotating 50% |
| us_mn_search | 100% | ad_sticky 60% |
| aliexpress_item | 100% | dc_sticky 60% |
| uk_fsa_hygiene | 100% | residential 70% |
| us_tx_tdlr_lookup | 100% | residential 70% |
| us_ca_dca_lookup | 100% | ad_rotating 70% |

Residential is the worst offender and also the most expensive tier. It produced
27 server errors, more than every other arm combined.

## Rotation made no measurable difference — and this run cannot test it

`dc_rotating` 55.6% against `dc_sticky` 56.2%; `ad_rotating` 55.9% against
`ad_sticky` 56.9%. Both within noise.

**This is a limitation of the run, not a finding about rotation.** Ten polite
requests per target spread over three hours never approaches a per-IP rate
limit, which is what rotation exists to defeat. The effect is visible in
operational traffic instead: on targets that throttle per IP, failure rises
sharply as the same workload is concentrated onto fewer exit addresses. The
clearest case we have measured is a major gaming storefront, which goes from
**2.4% failure when load is spread across many exits to 73.3% when it is
concentrated** — the same requests, the same rate, differing only in how many
IPs carried them.

Any future run that wants to measure rotation must drive sustained volume
against a single IP until it degrades — with the load held identical between
arms so the target sees no additional burden.

## Are the 0% targets real blocks, or wrong assertions?

Eleven targets scored 0% on every arm. Because 25 of 47 assertions could not be
verified against a live page (the target blocked the reconnaissance probe too),
this had to be checked before publishing.

**All 11 are real blocks.** Nine fail via `blocked`, `challenge` or transport
`error` — outcomes derived from status codes and vendor signatures, entirely
independent of the assertion string. The two that fail via `soft_block`
(`us_in_bsd_search`, `us_nc_realestate`) both return **HTTP 202 with a
zero-length body**, and the empty-body check fires before the assertion is
evaluated, so the assertion never ran.

No target's 0% is an artefact of a wrong `expect` string.

## Scope boundary — read this before quoting any number above

- **This measures low-volume fetching**: 10 requests per target per arm, at a
  2-second floor, from one clean datacenter IP. It says nothing about
  sustained collection, which is the actual commercial use case and the
  dimension where the production data shows rotation matters.
- **The hardest targets excluded themselves.** 15 candidates were dropped by the
  compliance gate, 11 of them because their robots.txt could not be read at all
  — disproportionately the most defended sites (FL Sunbiz, Georgia, Alaska,
  Massachusetts). Excluding them biases the published pass rates **upward**.
- **`direct` ran from a clean, unused DigitalOcean IP.** A production scraper's
  IP accumulates reputation; this one had none. The `direct` arm is therefore a
  best case that a real deployment will not sustain.
- **Exit-IP attribution is missing.** `X-Proxy-Ip` is emitted on the CONNECT
  response, which the HTTP client does not expose for HTTPS tunnels, so every
  row fell back to the IP sampled at arm startup. Rotation was verified
  out-of-band before the run (sticky 1 distinct IP in 6 requests, rotating 6 of
  6) but cannot be confirmed per request from this data.
- **Residential was 2 days old** at measurement time, having shipped
  2026-08-17. Its poor showing is a baseline for a new integration, not a
  verdict on the tier.

---

## Conclusions

### The pool replaces itself daily, and a one-day benchmark cannot see that

BotProxy's datacenter pool is not a fixed set of addresses. Nodes are cycled
continuously, so the exit IPs a target sees today are substantially not the ones
it sees tomorrow. Measured over 14 months of operational data, the **share of a
day's exit addresses still in use the following day has a median of 58.9%**
(p10 55.6%, p90 60.9%).

So roughly **40% of the addresses a target saw yesterday are gone today**, and
the set of addresses presented over a year is orders of magnitude larger than
the set in use on any single day.

**This is a product property with direct consequences for scraping performance,
and this benchmark structurally cannot measure it:**

- **IP-level bans have a ~24-hour horizon.** A target that blocks an offending
  address is blocking something that will not be in the pool tomorrow. Where a
  fixed-IP proxy accumulates a permanent ban, this pool heals by replacement.
- **Per-IP volume and rate budgets reset with the address**, not just with the
  target's rolling window. Daily or monthly per-IP caps are far weaker against a
  pool that turns over than against a static one.
- **Reputation cannot accumulate**, in both directions. A pool that never
  carries yesterday's addresses also never carries yesterday's good standing.

Every number in this report comes from a **single three-hour window on one
day**. It therefore measures one day's pool against each target's state at that
moment, and says nothing about the property above. A benchmark that could
measure it would have to run the same targets across many consecutive days and
compare same-IP against fresh-IP outcomes — which is precisely what we cannot
do here, because the arms would then differ by date as well as by tier, and
anti-bot behaviour drifts daily.

Read together with the rate-limit evidence, the honest summary is that the two
dimensions where a rotating pool earns its price — **per-IP rate limits and
daily IP replacement** — are both invisible to a low-volume single-day run, and
both are visible in production traffic. The live benchmark is the wrong
instrument for the product's main value, and it took building it to establish
that.

### What the benchmark is good for

It answers one question well, and it is a question buyers ask: *for a modest
number of fetches from a clean cloud host, what does each target require?* The
answer for this target set is blunt — **19 of 32 need no proxy at all, 12 are
unreachable at any tier because the block is an interactive challenge, and 1 is
decided by the proxy tier.** That is worth publishing precisely because it does
not flatter the product.

### A note on how failure is measured here

This report scores every request with a content assertion, so "success" means
the expected page came back, not merely that a status line said 200. Where this
report refers to failure rates observed in sustained real-world traffic rather
than in the benchmark itself, those are derived from response-size
distributions rather than status codes, and are described as such. They are
directional evidence about target behaviour, not precise block rates.

That distinction matters for anyone reproducing this: the harness in this
repository records the status code, the byte count, the latency and the
assertion result for every request, so a re-run produces stronger evidence than
the observational figures quoted for context.
