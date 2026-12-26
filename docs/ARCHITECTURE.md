# Selective routing architecture

[Selective Routing Algorithm](../README.md) · [Routing and release planning](../SELECTIVE_ROUTING.md)

## What runs where

![Offline qualification and human review produce an approved map. The runtime uses it to constrain selection. The release planner compares versions of the same map.](diagrams/architecture.svg)

| Stage | Owner | Input and output |
| --- | --- | --- |
| Design | [Offline planner](../routing_plan.py) | Compare one model and pairs on the same representative cases. Return a recommendation and its cost assumptions. |
| Approval | Application team | Validate on held-out workflows. Approve a map of task names to one or two primary IDs and optionally a separate fallback ID. |
| Request | [Router](../router.py) | Apply the map, request restrictions, quality and resource limits. Rank primaries first. If all fail, check the approved fallback or request review. |
| Execution | Application adapter | Invoke the selected model once, if requested. The application owns credentials, timeouts, budgets and any retries. |
| Change | [Release planner](../routing_plan.py) | Compare old and new maps alongside declared changes. Identify component tests and affected workflows. |

Only the runtime and the approved configuration are needed on the request path. Recommendations never modify production assignments automatically. Without a map, the original router considers the full catalog.

## Why limit the primary models?

For one task and *M* candidate models, the planner compares at most *M* single models and *M(M−1)/2* pairs. It uses existing evidence to score these choices. It makes no live model calls. Without a reserve, a fixed task offers one assignment, a selective task offers two. If *K* tasks each have two alternatives and every task runs once, there are at most 2ᴷ assignments across the workflow.

A reserve adds one possible model assignment for its task. The release planner counts it when you supply `task_fallbacks`. Review is an application action and adds no model pair.

When you change the approved map, review both the [release scope](../SELECTIVE_ROUTING.md#3-plan-release-tests) and [end-to-end outcomes](EVALUATION.md). A change in one model’s output can affect later steps.

## Dispatch flow

1. **Validation & complexity source:** Routing validation runs first; input errors return without invoking the classifier. A valid no-match result is not an input error. If the caller provides a non-empty `complexity` on a valid `request` dict, it is used directly (`complexity_source="caller"`). Otherwise, if a `classifier` callable was provided (and `request` is a dict), `classifier(payload, request)` runs once with the original request, then the returned complexity is added to a shallow copy for routing (`complexity_source="classifier"`); any exception raised by the classifier propagates directly. With neither, `complexity_source` is `"none"`.
2. **Selection & qualification (`route_request`):** Validates `options`, `catalog` (including unique trimmed model IDs), and `request`; evaluates models within the configured task pool (the entire catalog by default); and ranks qualified models with the transitive exact `Decimal` tuple key.
   If all primaries fail, evaluate the configured reserve once under identical constraints. A qualifying reserve is the only candidate eligible for dispatch. No primary model has been called.
3. **No-match path:** If validation fails, no model qualifies, or a classifier returns an invalid, empty, or unknown tier, `dispatch_step` returns `status="no_match"` with `adapter_called=False`, `response=None`, and full diagnostics in `decision`. The application can use `decision["next_action"]` to hold the request for review or correct invalid inputs.
4. **Adapter check:** If a model is selected, `dispatch_step` checks that `adapters` is a `Mapping` with a callable registered under `model_id`. If not, it returns `status="missing_adapter"` with `adapter_called=False` and does **not** fall back to another model.
5. **Single dispatch:** Otherwise `adapter(payload, decision)` is invoked exactly once. Any exception propagates directly to the caller (no retries or implicit fallback); a returned value is wrapped in the `status="dispatched"` envelope alongside `model_id`, `complexity_source`, and `decision`.

<details>
<summary>Trace validation, classification and adapter outcomes</summary>

The diagram below traces a single call to `dispatch_step` (or `AgentStepRouter.run_step`), showing every branch implemented in `router.py`:

```mermaid
flowchart TD
    Caller["Caller / Agent Loop (catalog, adapters, request, payload, optional classifier, options)"]
    HasComplexity{"request is dict with non-empty complexity?"}
    UseCaller["Use caller complexity (complexity_source = caller)"]
    HasClassifier{"Optional classifier provided and request is dict?"}
    RunClassifier["Call classifier(payload, request) (errors propagate; shallow copy; source = classifier)"]
    NoComplexity["Leave complexity unset (complexity_source = none)"]
    Route["route_request: validate options, unique trimmed IDs, request; apply task routes and qualification gates; rank by exact Decimal key"]
    Qualified{"Primary selected?"}
    Backup{"Approved fallback passes the same gates?"}
    Review["Return no_match with review action"]
    NoMatch["Return status = no_match (adapter_called = False, response = None, no adapter invoked)"]
    HasAdapter{"adapters is Mapping and adapters[model_id] is callable?"}
    MissingAdapter["Return status = missing_adapter (adapter_called = False, response = None, no fallback)"]
    Invoke["Call adapter(payload, decision) once (no retry or fallback)"]
    AdapterErr["Exception propagates directly to caller"]
    Dispatched["Return status = dispatched (adapter_called = True, response, model_id, decision)"]

    Preflight["route_request: validate inputs before classifier callback"]
    ValidInputs{"input_errors empty?"}
    ValidTier{"Classifier returned non-empty configured tier?"}
    Caller --> Preflight
    Preflight --> ValidInputs
    ValidInputs -- "No" --> NoMatch
    ValidInputs -- "Yes" --> HasComplexity
    HasComplexity -- "Yes" --> UseCaller
    HasComplexity -- "No" --> HasClassifier
    HasClassifier -- "Yes" --> RunClassifier
    HasClassifier -- "No" --> NoComplexity
    UseCaller --> Route
    RunClassifier --> ValidTier
    ValidTier -- "No" --> NoMatch
    ValidTier -- "Yes" --> Route
    NoComplexity --> Route
    Route --> Floor{"Quality floor present if required?"}
    Floor -- "No" --> NoMatch
    Floor -- "Yes" --> Qualified
    Qualified -- "No" --> Backup
    Backup -- "Yes" --> HasAdapter
    Backup -- "No" --> Review
    Qualified -- "Yes" --> HasAdapter
    HasAdapter -- "No" --> MissingAdapter
    HasAdapter -- "Yes" --> Invoke
    Invoke -- "Raises" --> AdapterErr
    Invoke -- "Returns value" --> Dispatched
```


</details>

## Policy Formula & Transitive Ranking

All cost and quality comparisons use exact `Decimal(str(...))` arithmetic with **no tolerance epsilon** relaxing budgets or quality thresholds:

```text
uncached_input_tokens  = Decimal(input_tokens) - Decimal(cached_input_tokens)   # cached <= input
cached_price           = Decimal(cached_input_price_per_1m) if provided else Decimal(input_price_per_1m)
buffered_output_tokens = ceil(Decimal(output_tokens) * Decimal(output_growth_factor))
effective_min_quality  = max(request.min_quality, complexity_tier.min_quality)
effective_capabilities = union(request.required_capabilities, complexity_tier.required_capabilities)
estimated_cost         = (uncached_input_tokens * Decimal(input_price_per_1m) + Decimal(cached_input_tokens) * cached_price + Decimal(output_tokens) * Decimal(output_price_per_1m)) / 1,000,000
headroom_cost          = (uncached_input_tokens * Decimal(input_price_per_1m) + Decimal(cached_input_tokens) * cached_price + Decimal(buffered_output_tokens) * Decimal(output_price_per_1m)) / 1,000,000
effective_quality      = max(Decimal(0), Decimal(score) - Decimal(uncertainty_multiplier) * Decimal(margin))
```

**Shared cache estimate:** `cached_input_tokens` is one request-wide estimate applied to all candidates, not a per-model cache lookup. Model-specific cache states can differ; use `0` unless the estimate is valid across the candidates being compared.

**Cached-input pricing semantics:** `cached_input_tokens` is a subset of `input_tokens`, so total billed input tokens always equal `uncached_input_tokens + cached_input_tokens == input_tokens` (never double-counted). Cache hits are never assumed: if a model omits `cached_input_price_per_1m`, all input tokens are conservatively billed at `input_price_per_1m` (`cached_pricing_applied=False`). When `cached_input_tokens == 0`, the formula reduces identically to the standard uncached calculation.

Qualified models (those passing every gate) are ranked using a single transitive tuple sort key (a strict total order once unique `model_id`s are enforced):

1. Lowest exact `estimated_cost` (`Decimal`)
2. Lowest exact `headroom_cost` (`Decimal`)
3. Known `effective_quality` ahead of `None`, then highest exact `effective_quality` (`Decimal`)
4. Highest `context_limit`
5. Ascending lexicographical `model_id`

## Project files

- `router.py` — Reusable routing and dispatch module (`route_request`, `dispatch_step`, `AgentStepRouter`), helper utilities (`compute_buffered_output_tokens`, `estimate_cost`, `format_cost`), `DEFAULT_COMPLEXITY_REQUIREMENTS`, `DEFAULT_OPTIONS`, `ILLUSTRATIVE_CATALOG`, and a runnable offline mock-adapter demo.
- `routing_plan.py` — Offline model comparison and component regression planning.
- `demo/` — Simulator builder, HTML template and example screenshot.
- `test_selective.py` — Selective routing, workload replay, release scope and demo tests.
- `test_router.py` — Focused `unittest` suite (52 tests) covering selection, missing evidence, uncertainty margins, constraints, duplicate IDs, headroom, optional latency, allowlists, cached-input pricing, backwards compatibility, transitive tie-breaking, complexity tiers, optional classifier behavior, adapter dispatch, error propagation, offline OpenAI adapter wiring, and HTML documentation checks.
- `index.html` — Offline HTML reference with a local preview image.
- `README.md` — Problem, approach and simulator quick start.

## Environment Reference

- **Python:** 3.10+ recommended (uses `from __future__ import annotations` and stdlib only; verified on Python 3.14.5).
- **Dependencies:** None (pure Python standard library: `collections.abc`, `decimal`, `math`, `typing`).
- **Credentials / Network:** None required by `router.py` itself. Provider SDKs and credentials live exclusively inside your own adapter callables.

No installation or build step is required. Run from the repository root, or copy `router.py` directly into your project:

```bash
python3 router.py
```

## Related Work

- **RouteLLM** — <https://arxiv.org/abs/2406.18665> (prior work on learned LLM routing between stronger and weaker models; cited for context only, with no comparative evaluation).
- **UCCI** — <https://arxiv.org/abs/2605.18796> (cited as related work; no claims of verified novelty, replication, or measured improvement).

## Portfolio example

Follow the planner, reserve and review paths in the [offline portfolio lab](../lab/README.md).
