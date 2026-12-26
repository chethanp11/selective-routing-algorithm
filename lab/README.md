# When does routing pay back?

Open [index.html](index.html) from a local copy. Try **Conversation**, **Extra review** and **Analyst**. Use **Trace a request** to see where a summary falls short. **Plan tests** shows why a seemingly small change reaches downstream teams.

[When Does Model Routing Become Economically Justified?](https://chethan-space.vercel.app/insights/when-is-a-second-model-worth-it) · [How assignments multiply](https://www.youtube.com/watch?v=fV84oBQuaVo&t=24s)

[Watch the cost comparison](https://www.youtube.com/watch?v=PkHlRWbKfAc) · [How Does Model Routing Adapt as Tasks Get Harder?](https://www.youtube.com/watch?v=HVwal_nJEIg) · [See the missed requirement at 00:56](https://www.youtube.com/watch?v=HVwal_nJEIg&t=56s)

## Reproduce the example

Python 3.10+ and Node.js 18+ with standard libraries suffice. Run from the repository root. No keys, network or model access required.

```sh
python3 -m lab.portfolio
node lab/economics.cjs lab/sample.json
node lab/economics.cjs
python3 -m lab.build
python3 -m unittest lab.test_lab
node --test lab/test.cjs
```

The sample overrides volume, review and A's consistency. It selects A. Each CLI run replaces lab/results.json with its monthly ledgers. The command without arguments restores the nine scenarios. The Python replay regenerates traces.json and the build embeds those traces and the same JavaScript engine in index.html. Expect five Python and nine Node tests.

## One decision at a time

```mermaid
flowchart TD
  P[Planner with definitions and tools] --> R{Approved drafter}
  R -->|Routine| S[Small]
  R -->|Investigation| M[Medium]
  R -->|Unavailable| F{Eligible reserve?}
  F -->|Yes| V[Reserve]
  F -->|No| H[Hold for review]
  S --> Q{Check evidence}
  M --> Q
  V --> Q
  Q -->|Missing analysis| P
  Q -->|Missing data| H
  Q -->|Reconciles| A[Accept supported claims]
```

The fixture calls route_request with scripted complexity. Model-only costs are $0.045 for a summary, $0.060 for a recognised variance and $0.105 for a missed variance with one replan. A reserve replaces an unavailable Medium. An exhausted reserve or incomplete extract holds the answer. The $25,000 and −$5,000 movements explain a $20,000 change arithmetically. They do not establish causation.

The separate release exercise calls evaluation_plan. For a shared prompt, one planner and two primary drafting choices require 300 component runs. This exercise excludes the optional reserve until the fallback scenario. Count two checks per affected stage plus three per routing replay task. At 30 seconds per check and $60 per hour, 311 checks cost $155.50. This illustrative estimate is separate from the full release budget below. In a live deployment, include all approved reserves, critical paths, safety and adversarial cases.

## Budget in dollars

One cycle per request uses 2,000 input and 500 output tokens per call. Input rates per million are $1.25, $5, $10 and $7.50 for Small, Medium, Capable and Reserve. Output rates are four times those. A uses Medium throughout, B fixes Capable for planning and Medium for drafts, C routes drafts only. The same exceptional reserve policy applies to all three.

At 100,000 requests per month, 80% routine, 10% of complex cases initially missed by C, charge B and C for the final Medium once per complex case. C saves $1,200 gross, then spends $90 on wasted work, $100 on selection, $310 on maintenance and $300 on extra release evaluation.

Shared costs include 2% Medium retries ($40), 1% of complex drafts using a reserve instead ($2 premium) and 1% human review ($2,000). Support before extra maintenance is $200/$300/$300 monthly. Evaluation before extra regression costs $100/$200/$200 per release. Assume one release a month. Only C adds setup of 80 hours at $60.

| Design | Monthly operating cost | Cost per accepted answer over 24 months | Assumed consistency |
| --- | ---: | ---: | ---: |
| A | $6,342 | $0.06406 | 95% |
| B | $8,542 | $0.08628 | 99% |
| C | $8,142 | $0.08426 | 99% |

Count every attempt in spending. Divide cumulative spend including setup by accepted answers (99% for all three). A misses the 98% floor. At the starting mix C saves $0.0101 per request before $610 monthly fixed overhead. Operating break-even is 60,397 requests. Payback first occurs in month 12. Over 24 months C saves $4,800 against B. Extra review of 0.2 percentage points eliminates operating savings.

## What to measure in a pilot

Replay the same held-out questions in each design. Separate summary and variance cases, analyst and conversational users. Blind graders to the route. Repeat identical inputs and score material agreement, reconciliation, unsupported claims, refusals, latency, review minutes and final acceptance by group. Reject critical failures. Require acceptable consistency and latency and positive net savings within the application's useful life against the cheapest eligible fixed option. Recheck after a prompt or model change.

These are scenarios, with no measured model quality. The calculator assumes common acceptance and mean service times (two or three seconds plus retry and routing allowances), excluding reviewer waits. It does not estimate tail latency, outages, the cost of escaped errors, tax or discount rates. Annual demand and price changes compound monthly. First payback can reverse with falling prices. Inspect the full curve. Replace the fixed assumptions and measure differences in acceptance before a procurement decision.
