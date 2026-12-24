# Router API reference

[Selective Routing Algorithm](../README.md) · [Routing and release planning](../SELECTIVE_ROUTING.md)

Use [the integration guide](INTEGRATION.md) for complete examples and [the architecture guide](ARCHITECTURE.md) for selection and dispatch logic.

## Offline planning

| Function | Purpose |
| --- | --- |
| `recommend_route(catalog, workload, *, extra_pair_cost, options=None)` | Compare eligible single models and pairs for one task, including the incremental cost of the second model. |
| `evaluation_plan(routes, *, cases_per_pair, previous_routes=None, task_fallbacks=None, previous_fallbacks=None, changed_tasks=(), changed_models=(), ranking_changed=False)` | Identify new, changed and retired pairs. Report component runs and tasks needing routing or workflow review. |
| `validate_task_routes(routes)` | Check the map structure independently of catalog availability. Raise `ValueError` for invalid entries. |

Supply the current and previous fallback maps to count reserve pairs in component runs and assignment bounds. The offline recommender compares primary models only. It rejects both runtime maps.

The first two functions live in `routing_plan.py`. The validator and runtime API live in `router.py`. [Planning examples and assumptions](../SELECTIVE_ROUTING.md#integration).

## Public API Overview

| Symbol | Purpose |
| --- | --- |
| `route_request(catalog, request, options=None)` | Selects the cheapest qualifying primary or an eligible reserve without invoking an adapter. |
| `dispatch_step(catalog, adapters, request, *, payload=None, classifier=None, options=None)` | Selects a model and invokes `adapters[model_id](payload, decision)` once. |
| `AgentStepRouter(catalog, adapters, *, classifier=None, options=None)` | Thin convenience wrapper exposing `.route(request)` and `.run_step(request, payload=None)`. |
| `compute_buffered_output_tokens(output_tokens, output_growth_factor)` | Computes `ceil(Decimal(output_tokens) * Decimal(output_growth_factor))`. |
| `estimate_cost(input_tokens, output_tokens, input_price_per_1m, output_price_per_1m, *, cached_input_tokens=0, cached_input_price_per_1m=None)` | Computes baseline or headroom cost as a `float` (exact `Decimal` internally; no double-counting of cached input). |
| `format_cost(cost)` | Formats a cost value for human-readable logging (`$0.000256`, `$0.0123`, or `—`). |

## Configuration & Inputs

### 1. Model Catalog (`catalog`)

A `list` or `tuple` of model dictionaries. Every valid model `id` (whitespace-trimmed) **must be unique** across the catalog; duplicate IDs are rejected deterministically with `status="no_match"` and `input_errors`.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | `str` | Yes | Unique, non-empty provider-neutral model identifier (used to look up `adapters[id]`). |
| `input_price_per_1m` | `int \| float` | Yes | Finite price per 1,000,000 uncached input tokens (`>= 0`; booleans rejected). |
| `cached_input_price_per_1m` | `int \| float` | No | Optional finite price per 1,000,000 cached input tokens (`>= 0`). If omitted when `cached_input_tokens > 0`, falls back conservatively to `input_price_per_1m` (no assumed cache discount). |
| `output_price_per_1m` | `int \| float` | Yes | Finite price per 1,000,000 output tokens (`>= 0`; booleans rejected). |
| `estimated_latency_ms` | `int \| float` | No | Optional finite caller-supplied estimated latency in **milliseconds** (`>= 0`). Required only when the step sets `max_latency_ms`. |
| `context_limit` | `int \| float` | Yes | Total input (including cached input) + output token limit (`> 0`). |
| `max_output_tokens` | `int \| float` | No | Optional completion token cap (`> 0`). |
| `capabilities` | `list[str] \| tuple[str, ...]` | No | Supported capability tags (e.g., `["json_mode", "tool_calling", "reasoning"]`). |
| `supported_complexities` | `list[str] \| tuple[str, ...]` | No | Allowed complexity tiers (e.g., `["low", "medium"]`). Omit to allow any tier subject to quality and capability gates. |
| `enabled` | `bool` | No | Defaults to `True`. Set `False` to exclude without deleting the entry. |
| `provider` | `str` | No | Display label only; does not affect ranking. |
| `quality` | `dict[str, dict]` | No | Map of `task -> {"score": float in [0, 1], "margin": float >= 0}`. |

### 2. Per-Step Request (`request`)

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `input_tokens` | `int \| float` | Yes | Total estimated prompt/input tokens (`>= 0`, **including** any cached subset). |
| `cached_input_tokens` | `int \| float` | No | Optional estimated subset of `input_tokens` served from cache (`0 <= cached_input_tokens <= input_tokens`; default `0`). Never double-counted, and still counts toward `context_limit`. |
| `output_tokens` | `int \| float` | Yes | Estimated baseline completion/output tokens (`>= 0`). |
| `task` | `str` | Conditional | Lookup key inside `model["quality"]`. Required when quality gating is active. |
| `complexity` | `str` | No | Explicit caller-supplied tier (`"low"`, `"medium"`, or `"high"` by default). |
| `output_growth_factor` | `int \| float` | No | Multiplier for output-growth headroom (`>= 1`; defaults to `1.25`). |
| `max_cost` | `int \| float` | No | Hard per-step estimated budget ceiling (`>= 0`) checked against both baseline and headroom costs. |
| `max_latency_ms` | `int \| float` | No | Optional per-step latency limit in **milliseconds** (`>= 0`). Excludes models missing `estimated_latency_ms` or exceeding this limit; omitted preserves legacy behavior. |
| `allowed_model_ids` | `list[str] \| tuple[str, ...]` | No | Optional explicit caller-controlled allowlist of eligible model IDs (for sensitivity/criticality routing). `None` imposes no allowlist; `[]` permits zero models. Not automatic governance. |
| `min_quality` | `int \| float` | No | Minimum LCB quality score in `[0, 1]`. Combined via `max` with the complexity tier's floor. |
| `uncertainty_multiplier` | `int \| float` | No | Multiplier `k >= 0` applied to `margin` (`LCB = max(0, score - k * margin)`; default `1.0`). |
| `required_capabilities` | `list[str] \| tuple[str, ...]` | No | Required capability tags. Combined via `union` with the complexity tier's capabilities. |

### 3. Complexity Tiers (`DEFAULT_COMPLEXITY_REQUIREMENTS`)

| `complexity` | `min_quality` (LCB) | `required_capabilities` | Typical Agent Step |
| --- | --- | --- | --- |
| `"low"` | `0.70` | `()` | Formatting, simple extraction, classification |
| `"medium"` | `0.78` | `()` | Standard synthesis, structured tool calls |
| `"high"` | `0.85` | `("reasoning",)` | Planning, verification, conflict resolution |

Complexity is **always explicit and caller-supplied** unless you pass a `classifier(payload, request)` callable to `dispatch_step` or `AgentStepRouter`. Even when `classifier` is provided, it is **only** invoked if `request["complexity"]` is omitted or empty (`None` / `""`). Caller-supplied values always take precedence and are never overwritten; the dispatcher does not mutate `request`, but the classifier receives the original dict and should treat it as read-only. Request and options validation runs before the callback, so malformed inputs never invoke it. A configured classifier must return a nonempty string naming a configured tier (surrounding whitespace is trimmed). `None`, empty, non-string, and unknown results return `no_match` with a classifier diagnostic and no adapter call. Without a classifier, omitted complexity remains optional.

### 4. Policy Options (`options`)

| Option | Default | Description |
| --- | --- | --- |
| `default_output_growth_factor` | `1.25` | Fallback `output_growth_factor` (`>= 1`). |
| `default_uncertainty_multiplier` | `1.0` | Fallback `uncertainty_multiplier` (`>= 0`). |
| `require_quality_evidence` | `False` | Boolean only (`True`/`False`); other types, including `None`, return `no_match`/`input_errors`. Requires valid task quality evidence + margin even when no `min_quality` floor is set. |
| `task_routes` | Omitted | Optional non-empty dict of task names to lists or tuples of one or two distinct, trimmed model IDs. Explicit `None` is invalid. Requires an effective quality floor. |
| `task_fallbacks` | Omitted | Optional dict mapping a task in `task_routes` to one distinct, trimmed reserve ID. Requires `task_routes`. The request allowlist and all qualification checks still apply. |
| `complexity_requirements` | `DEFAULT_COMPLEXITY_REQUIREMENTS` | Non-empty dict overriding tier definitions. |

The entire complexity map is validated before request processing, including unused tiers. Keys must be nonempty strings (not whitespace-only), and each tier must be a dict containing only `min_quality` and/or `required_capabilities`. Unknown keys (including typos) are rejected. Non-`None` `min_quality` values must be finite numbers in `[0, 1]` (not booleans); non-`None` `required_capabilities` must be lists/tuples of nonempty, non-whitespace strings. Both fields may be omitted or `None`; empty capability sequences are valid. Malformed configuration returns `no_match` with `input_errors`, without invoking an adapter or mutating caller inputs.

## Selective routing diagnostics

With `options["task_routes"]`, a task needs an approved entry, a quality floor and valid evidence. An unknown task or a missing approved model ID produces an input error for that task. A valid request with no effective quality floor can still receive one from a classifier during dispatch. Without a floor, selection returns `no_match`.

The request summary adds the following fields for a valid assignment.

| Field | Meaning |
| --- | --- |
| `route_mode` | `fixed` for one primary ID, `selective` for two |
| `approved_model_ids` | Sorted IDs for the task, including the reserve if configured |
| `effective_model_ids` | IDs after applying the request allowlist, before the other checks |
| `fallback_model_id` | Approved reserve for this task, present only when configured |
| `fallback_checked` | With a configured reserve, true only when no primary qualified and the reserve was evaluated |

The candidate list covers only evaluated models. If any primary qualifies, the reserve stays out of ranking even if cheaper. Models outside the pool never enter ranking. Without `task_routes`, the router considers the full catalog.

## Returned Results & Error Handling

### `route_request` return dict

- `status`: `"selected"` or `"no_match"`
- `next_action`: `dispatch` for a selected model, `review` when no eligible model remains, or `check_inputs` for invalid inputs or a missing required floor. This is a routing decision. The application owns review and should check dispatch status before using a response.
- `selected`: ranked #1 candidate dict when selected, else `None`
- `reason`: human-readable summary
- `candidates`: `qualified + excluded`
- `qualified`: eligible candidates sorted in exact ranking order (each assigned 1-based `rank`)
- `excluded`: ineligible candidates sorted by `model_id`, each with every failed check in `exclusions`
- `request_summary`: normalized request including effective `min_quality`, `required_capabilities`, and `buffered_output_tokens` (`None` on input error)
- `policy`: `{"name": "lcb-headroom-min-cost", "version": "1.5.0"}`
- `input_errors`: validation error strings (non-empty for invalid catalog/options/request or duplicate IDs)

Each candidate dict also exposes `cached_pricing_applied` (`bool`) and `estimated_latency_ms` (`float | None`). `request_summary` includes `cached_input_tokens`, `uncached_input_tokens`, `max_latency_ms`, and `allowed_model_ids`.

### `dispatch_step` / `AgentStepRouter.run_step` return dict

- `status`:
  - `"dispatched"` — selected model's adapter was called once; `response` holds its return value.
  - `"no_match"` — routing failed or no model qualified (including invalid classifier output); `adapter_called=False`, `response=None`.
  - `"missing_adapter"` — routing selected a model, but `adapters` is not a `Mapping` or lacks a callable for `model_id`; `adapter_called=False`, `response=None`. No fallback model is called.
- `model_id`: selected model ID (`None` for `"no_match"`)
- `response`: adapter return value when `"dispatched"`, else `None`
- `adapter_called`: `bool`
- `complexity_source`: `"caller"`, `"classifier"`, or `"none"`
- `decision`: full dictionary from `route_request(...)`
- `error`: error message for `"no_match"` / `"missing_adapter"`, else `None`

### Exclusion Codes

Each excluded model collects **all** applicable codes:

- `invalid_model_spec`
- `model_disabled`
- `not_in_allowlist`
- `missing_latency_estimate`
- `latency_limit_exceeded`
- `complexity_not_supported`
- `missing_capability`
- `context_limit_exceeded`
- `context_headroom_exceeded`
- `output_limit_exceeded`
- `output_headroom_exceeded`
- `missing_task_key`
- `missing_quality_evidence`
- `missing_uncertainty_evidence`
- `quality_lcb_below_threshold`
- `budget_exceeded`
- `budget_headroom_exceeded`

### Exception Propagation

Fallback selection precedes dispatch. An exception never triggers a second model call.

- If a caller-supplied `adapter` raises an exception, it propagates directly.
- If a caller-supplied `classifier` raises an exception, it propagates directly.
- If `classifier` returns an invalid, empty, or unknown tier, `dispatch_step` returns `status="no_match"`, `adapter_called=False`, and a classifier diagnostic in `decision["input_errors"]`. Malformed requests/options are rejected before invoking the classifier.

## Limitations & Non-Claims

- **Illustrative data only:** bundled prices, latency estimates, limits, and quality records are synthetic examples.
- **No automatic complexity inference:** callers must supply `complexity` or provide their own `classifier` callback.
- **Estimates, not enforced limits or guarantees:** `input_tokens`, `cached_input_tokens`, `output_tokens`, and `estimated_latency_ms` are caller-supplied estimates. `max_cost` and `max_latency_ms` filter only against those estimates—they are **not** enforced provider-side output, spend, or SLA caps. Actual usage, billing, and elapsed latency can differ; the integrator must enforce hard limits in its adapter or provider settings as appropriate.
- **Allowlist is caller-controlled, not automatic governance:** `allowed_model_ids` lets the caller restrict eligible models for sensitive or critical steps; `router.py` does not detect sensitivity, PII, or compliance requirements automatically.
- **Capabilities filter only:** declared capability tags (such as `"json_mode"`) only filter model selection and do **not** automatically enable provider features; adapters must configure those parameters explicitly in the provider call.
- **No built-in SDKs, retries, compression, or caching:** adapter lifecycle, timeouts, retry/escalation policies, prompt compression, and caching belong in the calling application.
- **Unmodeled operational factors:** rate limits, cache write surcharges, batch discounts, streaming, tool loops, and privacy/data-residency enforcement are out of scope.
- **Simple linear heuristic:** `score - k * margin` is not a statistical guarantee unless supplied margins are calibrated for the target task distribution.
- **No novelty, correctness, savings, or optimality claims:** no empirical benchmarks, measured production savings, or global optimality guarantees are claimed.
