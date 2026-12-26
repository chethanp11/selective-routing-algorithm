# Selective routing design and requirements

[Overview](README.md) · [Architecture](docs/ARCHITECTURE.md) · [Integration guide](docs/INTEGRATION.md) · [Evaluation guide](docs/EVALUATION.md)

## Strategy

Start with one approved model for each task. Add a second only where variation
**within that task** has value. A cheap model might handle routine SQL while a
stronger model handles requests that require reasoning. If both models always
handle the same requests and one always costs less, keep that one fixed.

Separate three decisions:

1. **Offline design.** On representative requests with traffic counts, compare
   the cheapest fixed model that covers every case with pairs from a curated
   shortlist. Use existing evidence. No model calls are needed for this screen.
2. **Release approval.** Validate the proposed task–model pairs against held-out
   cases and the complete workflow. Approve the map explicitly. A newly added
   catalog entry must never expand it.
3. **Runtime.** Apply the approved map before qualification and ranking.
   Check an approved fallback only when all primaries fail. Keep every constraint.

This reduces the number of combinations the team must support. Filtering a
catalog in Python alone would save no model evaluations.

## Requirements and acceptance criteria

| ID | Required behaviour |
| --- | --- |
| R1 | With no route map, preserve the current API, selection and dispatch behaviour. With a map, support one fixed ID or two primary IDs per task plus one optional approved fallback. Reject empty, malformed, ambiguous or unknown assignments. |
| R2 | A request allowlist can only narrow the approved set. Require task evidence and a quality floor in selective mode. Keep complexity, context, headroom, budget, latency and capability checks. Apply identical checks to the fallback. Return a review action when no approved model qualifies. |
| R3 | Report mode, approved IDs and effective IDs. Keep routing deterministic and ensure both dispatch APIs enforce the same boundary, including after classification. |
| R4 | For one task, prefer the best feasible fixed model unless a pair covers otherwise unserviceable requests or beats it after incremental costs. Require full coverage of supplied cases. Never silently drop hard cases or apply a recommendation. |
| R5 | Produce a deterministic component test plan for initial sign-off and changes to prompts, models or routes. Deduplicate overlapping changes. Surface removed pairs and separate routing and workflow checks. |
| R6 | Demonstrate four tasks and four models with one selective task. Expect five supported pairs, two possible assignments and 500 component runs at 100 cases per pair. Test both easy and hard requests, poor economics, stale assignments and rejection paths. |

## How to decide

Estimate all costs over the same period. Include the incremental cost of
evaluation, human review, maintenance and routing overhead in the price of
supporting a second model. Compare measured task success and cost per accepted
workflow against the best fixed baseline before sign-off. A higher request
volume can change the answer without a change in model prices.

## Integration

### 1. Screen a shortlist offline

Use representative, preclassified requests for **one task** with positive
integer traffic counts. Use one common period and currency. The catalog should
contain only models you are willing to consider. A scoring gap means you lack
evidence, so investigate it before concluding that no model can do the job.

```python
from router import ILLUSTRATIVE_CATALOG
from routing_plan import recommend_route

catalog = [m for m in ILLUSTRATIVE_CATALOG if m["id"] in {
    "edge-tiny", "fast-balanced", "mid-engineer", "frontier-max"
}]
base = dict(task="coding", input_tokens=1000, output_tokens=200)
workload = [
    ({**base, "complexity": "medium"}, 90_000),
    ({**base, "complexity": "high"}, 10_000),
]
proposal = recommend_route(catalog, workload, extra_pair_cost=200)
assert proposal["reason"] == "net_savings"
assert proposal["best_fixed_model"] == "frontier-max"
assert proposal["pair_net_savings"] == 253.6
```

The planner runs the same quality and capability gates as the runtime once per
request row. It then compares single models and pairs using those results. Cost
is the sum of each row's lowest qualifying estimated cost times its count. A
pair adds the supplied overhead once per period. Pass shared tier or headroom
options through `options`. Keep the approval map out of this offline comparison.

| Result | Decision |
| --- | --- |
| `prefer_fixed` | A single model covers every case and no pair is cheaper after costs. A tie stays fixed. |
| `net_savings` | A pair covers every case and costs less than the best fixed model after overhead. |
| `coverage` | Only a pair has full coverage. No fixed cost comparison exists. Review affordability separately. |
| `no_match` mode | No singleton or pair covers the workload. Inspect zero-based `uncovered_rows`. If it is empty, the requests are individually feasible but no pair covers all of them. |

The planner scores at most *M + M(M−1)/2* subsets per task for *M* shortlisted
models. It never generates the cross-product of workflow paths. An unused model
can still require a discovery benchmark to collect evidence. Selective routing
limits the ongoing release commitment. It cannot remove that discovery cost.

### 2. Approve and enforce the map

Use held-out cases to test each proposed pair, including rare expensive errors
and cases near a tier boundary. Run end-to-end workflows with the actual
classifier, tools and adapters. Compare final answer quality, latency and total
cost including failures. Only then deploy the reviewed configuration.

```mermaid
flowchart TD
    A["Approved primaries for this task"] --> B["Intersect request allowlist"]
    B --> C["Check quality, capabilities and limits"]
    C --> D{"Any qualify?"}
    D -->|Yes| E["Choose the lowest estimated cost"]
    D -->|No| F{"Approved fallback passes the same checks?"}
    F -->|Yes| G["Select fallback"]
    F -->|No| H["Return no_match for application review"]
```

Use exact, versioned model IDs in the catalog, route map and adapter keys.
Configure `options["task_routes"]` in the application, outside user-controlled
input. Supply trusted quality thresholds and complexity tiers. One model is a
fixed choice and two models are peers, with no implied retry order. A missing
approved ID blocks that task until the map and catalog agree. An existing but
disabled model cannot win. Other tasks retain their own eligibility.

A request needs a task and either an explicit quality floor or a tier providing
one. In dispatch a classifier may supply that tier. A fixed assignment still
needs to pass all gates. Inspect `decision["request_summary"]` for
`route_mode`, `approved_model_ids` and the intersection `effective_model_ids`
before other gates. Inspect `excluded` for reasons within the evaluated pool.

Set `options["task_fallbacks"]` to a map such as `{"coding": "reserve-e"}` when
the catalog and adapters include that approved model. The reserve must be
distinct from the task’s primaries. Check `decision["next_action"]` to distinguish
a valid request needing review from an input error. The caller owns the review
queue. A missing adapter or failed provider call never triggers another call.

### 3. Plan release tests

![A coding prompt change and a model C upgrade overlap on coding with C. Retest three distinct pairs.](docs/diagrams/release.svg)

```python
from routing_plan import evaluation_plan

approved = {
    "extraction": ["edge-tiny"],
    "summarization": ["fast-balanced"],
    "reasoning": ["mid-engineer"],
    "coding": ["mid-engineer", "frontier-max"],
}
plan = evaluation_plan(
    approved, cases_per_pair=100, previous_routes=approved,
    changed_tasks=["coding"], changed_models=["mid-engineer"],
)
assert plan["component_runs"] == 300
assert plan["routing_replay_tasks"] == ["coding"]
assert plan["workflow_review_tasks"] == ["coding", "reasoning"]
```

| Release event | Extraction A | Summary B | Reasoning C | Coding C | Coding D | Runs |
| --- | :---: | :---: | :---: | :---: | :---: | ---: |
| Initial sign-off | ✓ | ✓ | ✓ | ✓ | ✓ | 500 |
| Coding prompt change | | | | ✓ | ✓ | 200 |
| Model C upgrade | | | ✓ | ✓ | | 200 |
| Both in one release | | | ✓ | ✓ | ✓ | 300 |
| Ranking-only change | | | | | | 0 |

The overlap, coding on C, is counted once. A zero in the last row still
requires replaying coding decisions and checking affected workflows.

- Include `task_fallbacks` and `previous_fallbacks` when the corresponding maps
  have reserves. Each extra task–model pair adds component tests. Swapping a
  primary and its reserve requires routing replay even when the pairs are unchanged.
- Omit `previous_routes` for initial qualification. Otherwise supply the last
  approved map. The planner identifies new and retired pairs automatically.
- For a model replacement, change its versioned ID in the routes, catalog and
  adapter mapping together. Test the new pairs and verify that retired IDs
  cannot be selected. For an in-place update, supply `changed_models`.
- Declare all affected tasks for prompt, quality criteria, data or tool
  changes in `changed_tasks`. For a shared requirement that affects every task,
  pass all task names. The planner does not inspect prompt text or detect version
  drift. Keep versioned evidence in the calling system.
- Use `ranking_changed=True` only when the qualification evidence remains valid.
  A changed classifier or qualification rule may require fresh component tests.
- Treat `workflow_review_tasks` as starting points for downstream checks. The
  planner has no knowledge of application dependencies. Include impacted
  workflows, refusal paths and regressions in your release process.

## Scope

This is a deterministic, per-task optimizer with a two-primary cap. The offline optimizer excludes reserves. It assumes
representative traffic and trusted task-level quality estimates. Missing or
biased examples, stale evidence, correlated errors, variable output lengths and
shared costs across tasks can change the real outcome. There is no automatic
approval, live learning or claim of a global optimum.

## Portfolio example

Trace a shared prompt change through release in the [offline portfolio lab](lab/README.md).
