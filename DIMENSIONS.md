# The dimensions the first benchmark missed

**Written 2026-08-18, after the first full run returned a null result.**

## The critique that prompted this

A rotating proxy is rarely bought because a target blocks datacenter IPs
outright — it is naive to expect our datacenter IP to succeed where any other
datacenter IP fails. It is bought because of **per-IP rate limits, per-IP volume
caps, and geographic restrictions**. None of those are visible to a benchmark
that fetches a page ten times, politely, from a clean IP.

That critique is correct, and it explains the first run's result rather than
merely adding to it: `direct` and `dc_plain` produced *identical* outcome
distributions across 1,280 requests, because the study asked "can I fetch this
page once?" when the buying question is "can I fetch it 50,000 times a day?"

## A harness defect the critique exposed

Investigating it surfaced a straightforward configuration error, ours not the
product's.

Per the product docs: every request uses a session; **with no session id a
"default" session is used**; the exit IP is chosen at session creation and held
for the session's life; and *"to force an IP change, just modify the session
ID"*. Sessions expire after 5 minutes idle, or at `limit_session_age`.

The first run passed **no session id at all**. Every datacenter arm therefore
held **one exit IP for the entire 76-minute run**. Worse, the benchmark
credentials were created programmatically and inherited the *model* default of
`limit_session_age=0` (no limit), while **the overwhelming majority of real
credentials carry the 60-second default**. The harness was configured unlike
almost every real deployment, and the "rotating proxy" arm did not rotate.

Both are fixed: credentials now carry `limit_session_age=60`, and session
behaviour is an explicit arm dimension rather than an accident.

**The completed run is not wasted — it is the sticky baseline.** It measured
exactly one configuration (one pinned IP per arm), which is the control the
rotation comparison needs.

## Dimension 1 — session behaviour (implemented)

| Arm | Session id | Exit IP behaviour |
|---|---|---|
| `direct` | — | benchmark host's own IP |
| `dc_sticky` | one fixed id per run | **one IP for the whole run** |
| `dc_rotating` | fresh random id per request | **new IP per request** |
| `ad_sticky` | fixed | one IP, Anti-Detect on |
| `ad_rotating` | random per request | new IP per request, Anti-Detect on |
| `residential` | random per request | residential pool, rotates its own exits |

Verified live: sticky arms returned 1 distinct exit IP across 6 requests;
rotating arms returned 6 of 6 distinct.

**The delta between `dc_sticky` and `dc_rotating` is the rotating-proxy value
proposition, measured directly.** Same target, same total request count, same
rate — the only difference is whether that load lands on one IP or many.

That framing also resolves the compliance tension. Deliberately driving a
government site into its rate limit would violate the study's own rule against
stress-testing third-party infrastructure. But the sticky/rotating comparison
puts **identical total load on the target either way**; only the distribution
across IPs changes. It adds no burden and isolates exactly the variable.

## Dimension 2 — per-IP rate limits, measured from production (done)

The load dimension can be measured on real targets at real volume **without
sending a single extra request**, because customers already run at volume and
the aggregator records, per user x target x day, the request count, the number
of distinct exit peers used, burst structure, and the sub-512-byte response
share.

The test: within one target, across many day-long observation windows, does the
small-response rate rise as **requests per exit IP** rises? A per-IP throttle should show
failure climbing as load concentrates; an outright datacenter block should show
failure flat regardless of how thinly load is spread.

Across the targets with enough sustained traffic to test, roughly **one in ten
shows a clear load-dependent failure pattern**. The strongest cases, giving the
failure rate when the same workload is spread across many exit IPs versus
concentrated on few:

| Target | failure @ low load | @ high load | delta | Spearman rho |
|---|---:|---:|---:|---:|
| steampowered.com | 2.4% | **73.3%** | **+70.9%** | 0.78 |
| datatables.net | 0.7% | 55.8% | +55.0% | 0.70 |
| mobiliteclub.fr | 0.0% | 38.4% | +38.4% | 0.76 |
| canva.com | 42.7% | 72.3% | +29.6% | 0.61 |
| aliexpress.com | 8.9% | 32.7% | +23.8% | 0.67 |

`steampowered.com` is the cleanest case in the corpus: **2.4% failure when load
is spread thinly across exits, 73.3% when concentrated** — a 71-point swing over
5.4M requests. That is per-IP rate limiting, and it is exactly what the live
benchmark could not see.

The negative results matter as much. On one heavily-loaded AWS WAF target,
Spearman rho is **-0.47**: failure does *not* rise with load even at extreme
concentration. That target's high failure rate is therefore not a throttle at
all, but a TLS-fingerprint block. Rotation would not help there; enabling
Anti-Detect might. Distinguishing the two cases is exactly what this dimension
is for.

**This is the strongest argument in the study for a rotating pool**, and it
comes from sustained real-world traffic rather than a synthetic run.

## Dimension 3 — geography (designed, not yet run)

Already evidenced incidentally: during compliance gating, `azre.gov` and
`ncrec.gov` served robots.txt normally to a US datacenter IP and returned 403 to
a European residential IP. **Exit geography, not fingerprint, was the binding
constraint** on those targets.

Design: hold tier and session behaviour constant, vary only the exit location
across the available pool (`us-ny`, `us-io`, `us-ca`, `ca-to`, `uk-lon`,
`de-fra`, `fr-par`, `es-mad`, `nl-am`, `in-bg`, `sg-sg`, `au-syd`), and record
status, content assertion and response size per location. Low volume, fully
compliant, and it directly answers "do I need US exits for US registries?" —
which for a proptech buyer is often the whole question.

The benchmark credentials' `limit_locations` has been cleared so any location
can be selected.

## What this changes about the deliverable

The "minimum viable tier" table currently answers *can this page be fetched
once*. It should answer *can this page be fetched at volume, from where*. The
per-target output should carry:

- pass rate sticky vs rotating at equal total load (does rotation help here?)
- requests-to-first-degradation on a single IP (where is the per-IP ceiling?)
- pass rate by exit country (is this geo-gated?)
- and only then the tier recommendation

A target where sticky and rotating are identical does not need a rotating proxy,
and the report should say so plainly for those targets.
