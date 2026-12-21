# Provider-Neutral LLM Router & Dispatcher (Python)

A small, zero-dependency Python module (`router.py`) for agentic AI applications that routes each agent step to an appropriate qualifying model—cheaper models for low-effort steps and more capable models for harder steps—and dispatches the step to a caller-supplied adapter callable.

Policy: **`lcb-headroom-min-cost v1.2.0`**

> **Illustrative example data:** All model IDs, prices, context limits, capabilities, and quality scores in `ILLUSTRATIVE_CATALOG` inside `router.py` are synthetic placeholders for demonstration only. They are not live vendor pricing or verified benchmark scores. No claims of measured cost savings or verified novelty are made.

## Repository Contents

- `router.py` — Reusable routing and dispatch module (`route_request`, `dispatch_step`, `AgentStepRouter`), helper utilities (`compute_buffered_output_tokens`, `estimate_cost`, `format_cost`), `DEFAULT_COMPLEXITY_REQUIREMENTS`, `DEFAULT_OPTIONS`, `ILLUSTRATIVE_CATALOG`, and a runnable offline mock-adapter demo.
- `test_router.py` — Focused `unittest` suite (32 tests) covering selection, missing evidence, uncertainty margins, constraints, duplicate IDs, headroom, transitive tie-breaking, complexity tiers, optional classifier behavior, adapter dispatch, error propagation, offline OpenAI adapter wiring, and HTML documentation checks.
- `index.html` — Standalone static HTML documentation (no JavaScript router).
- `README.md` — Practical setup, configuration, adapter integration, and API guide.

## Prerequisites & Setup

- **Python:** 3.10+ recommended (uses `from __future__ import annotations` and stdlib only; verified on Python 3.14.5).
- **Dependencies:** None (pure Python standard library: `collections.abc`, `decimal`, `math`, `typing`).
- **Credentials / Network:** None required by `router.py` itself. Provider SDKs and credentials live exclusively inside your own adapter callables.

No installation or build step is required. Run from the repository root, or copy `router.py` directly into your project:

```bash
python3 router.py
```

## Public API Overview

| Symbol | Purpose |
| --- | --- |
| `route_request(catalog, request, options=None)` | Selects the lowest-cost qualifying model without invoking any adapter. |
| `dispatch_step(catalog, adapters, request, *, payload=None, classifier=None, options=None)` | Selects a model and invokes `adapters[model_id](payload, decision)` once. |
| `AgentStepRouter(catalog, adapters, *, classifier=None, options=None)` | Thin convenience wrapper exposing `.route(request)` and `.run_step(request, payload=None)`. |
| `compute_buffered_output_tokens(output_tokens, output_growth_factor)` | Computes `ceil(Decimal(output_tokens) * Decimal(output_growth_factor))`. |
| `estimate_cost(input_tokens, output_tokens, input_price_per_1m, output_price_per_1m)` | Computes baseline or headroom cost as a `float` (exact `Decimal` internally). |
| `format_cost(cost)` | Formats a cost value for human-readable logging (`$0.000256`, `$0.0123`, or `—`). |

## Configuration & Inputs

### 1. Model Catalog (`catalog`)

A `list` or `tuple` of model dictionaries. Every valid model `id` (whitespace-trimmed) **must be unique** across the catalog; duplicate IDs are rejected deterministically with `status="no_match"` and `input_errors`.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `id` | `str` | Yes | Unique, non-empty provider-neutral model identifier (used to look up `adapters[id]`). |
| `input_price_per_1m` | `int \| float` | Yes | Finite price per 1,000,000 input tokens (`>= 0`; booleans rejected). |
| `output_price_per_1m` | `int \| float` | Yes | Finite price per 1,000,000 output tokens (`>= 0`; booleans rejected). |
| `context_limit` | `int \| float` | Yes | Total input + output token limit (`> 0`). |
| `max_output_tokens` | `int \| float` | No | Optional completion token cap (`> 0`). |
| `capabilities` | `list[str] \| tuple[str, ...]` | No | Supported capability tags (e.g., `["json_mode", "tool_calling", "reasoning"]`). |
| `supported_complexities` | `list[str] \| tuple[str, ...]` | No | Allowed complexity tiers (e.g., `["low", "medium"]`). Omit to allow any tier subject to quality and capability gates. |
| `enabled` | `bool` | No | Defaults to `True`. Set `False` to exclude without deleting the entry. |
| `provider` | `str` | No | Display label only; does not affect ranking. |
| `quality` | `dict[str, dict]` | No | Map of `task -> {"score": float in [0, 1], "margin": float >= 0}`. |

### 2. Per-Step Request (`request`)

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `input_tokens` | `int \| float` | Yes | Estimated prompt/input tokens (`>= 0`). |
| `output_tokens` | `int \| float` | Yes | Estimated baseline completion/output tokens (`>= 0`). |
| `task` | `str` | Conditional | Lookup key inside `model["quality"]`. Required when quality gating is active. |
| `complexity` | `str` | No | Explicit caller-supplied tier (`"low"`, `"medium"`, or `"high"` by default). |
| `output_growth_factor` | `int \| float` | No | Multiplier for output-growth headroom (`>= 1`; defaults to `1.25`). |
| `max_cost` | `int \| float` | No | Hard per-step budget ceiling (`>= 0`) checked against both baseline and headroom costs. |
| `min_quality` | `int \| float` | No | Minimum LCB quality score in `[0, 1]`. Combined via `max` with the complexity tier's floor. |
| `uncertainty_multiplier` | `int \| float` | No | Multiplier `k >= 0` applied to `margin` (`LCB = max(0, score - k * margin)`; default `1.0`). |
| `required_capabilities` | `list[str] \| tuple[str, ...]` | No | Required capability tags. Combined via `union` with the complexity tier's capabilities. |

### 3. Complexity Tiers (`DEFAULT_COMPLEXITY_REQUIREMENTS`)

| `complexity` | `min_quality` (LCB) | `required_capabilities` | Typical Agent Step |
| --- | --- | --- | --- |
| `"low"` | `0.70` | `()` | Formatting, simple extraction, classification |
| `"medium"` | `0.78` | `()` | Standard synthesis, structured tool calls |
| `"high"` | `0.85` | `("reasoning",)` | Planning, verification, conflict resolution |

Complexity is **always explicit and caller-supplied** unless you pass a `classifier(payload, request)` callable to `dispatch_step` or `AgentStepRouter`. Even when `classifier` is provided, it is **only** invoked if `request["complexity"]` is omitted or empty (`None` / `""`). Caller-supplied values always take precedence and are never overwritten; `request` is never mutated.

### 4. Policy Options (`options`)

| Option | Default | Description |
| --- | --- | --- |
| `default_output_growth_factor` | `1.25` | Fallback `output_growth_factor` (`>= 1`). |
| `default_uncertainty_multiplier` | `1.0` | Fallback `uncertainty_multiplier` (`>= 0`). |
| `require_quality_evidence` | `False` | Require valid task quality evidence + margin even when no `min_quality` floor is set. |
| `complexity_requirements` | `DEFAULT_COMPLEXITY_REQUIREMENTS` | Non-empty dict overriding tier definitions. |

## Architecture & Dispatch Flow

The diagram below traces a single call to `dispatch_step` (or `AgentStepRouter.run_step`), showing every branch implemented in `router.py`:

```mermaid
flowchart TD
    Caller["Caller / Agent Loop (catalog, adapters, request, payload, optional classifier, options)"]
    HasComplexity{"request is dict with non-empty complexity?"}
    UseCaller["Use caller complexity (complexity_source = caller)"]
    HasClassifier{"Optional classifier provided and request is dict?"}
    RunClassifier["Call classifier(payload, request) (errors propagate; shallow copy; source = classifier)"]
    NoComplexity["Leave complexity unset (complexity_source = none)"]
    Route["route_request: validate options, unique trimmed IDs, request; qualify all gates; rank by exact Decimal key"]
    Qualified{"status == selected?"}
    NoMatch["Return status = no_match (adapter_called = False, response = None, no adapter invoked)"]
    HasAdapter{"adapters is Mapping and adapters[model_id] is callable?"}
    MissingAdapter["Return status = missing_adapter (adapter_called = False, response = None, no fallback)"]
    Invoke["Call adapter(payload, decision) once (no retry or fallback)"]
    AdapterErr["Exception propagates directly to caller"]
    Dispatched["Return status = dispatched (adapter_called = True, response, model_id, decision)"]

    Caller --> HasComplexity
    HasComplexity -- "Yes" --> UseCaller
    HasComplexity -- "No" --> HasClassifier
    HasClassifier -- "Yes" --> RunClassifier
    HasClassifier -- "No" --> NoComplexity
    UseCaller --> Route
    RunClassifier --> Route
    NoComplexity --> Route
    Route --> Qualified
    Qualified -- "No" --> NoMatch
    Qualified -- "Yes" --> HasAdapter
    HasAdapter -- "No" --> MissingAdapter
    HasAdapter -- "Yes" --> Invoke
    Invoke -- "Raises" --> AdapterErr
    Invoke -- "Returns value" --> Dispatched
```

**Flow summary (text):**

1. **Complexity source:** If the caller provides a non-empty `complexity` on a valid `request` dict, it is used directly (`complexity_source="caller"`). Otherwise, if a `classifier` callable was provided (and `request` is a dict), `classifier(payload, request)` runs once on a shallow copy (`complexity_source="classifier"`); any exception raised by the classifier propagates directly. With neither, `complexity_source` is `"none"`.
2. **Selection & qualification (`route_request`):** Validates `options`, `catalog` (including unique trimmed model IDs), and `request`; evaluates every model against all gates without short-circuiting; and ranks qualified models with the transitive exact `Decimal` tuple key.
3. **No-match path:** If validation fails, no model qualifies, or a classifier returns an unknown tier, `dispatch_step` returns `status="no_match"` with `adapter_called=False`, `response=None`, and full diagnostics in `decision`. No adapter is invoked.
4. **Adapter check:** If a model is selected, `dispatch_step` checks that `adapters` is a `Mapping` with a callable registered under `model_id`. If not, it returns `status="missing_adapter"` with `adapter_called=False` and does **not** fall back to another model.
5. **Single dispatch:** Otherwise `adapter(payload, decision)` is invoked exactly once. Any exception propagates directly to the caller (no retries or implicit fallback); a returned value is wrapped in the `status="dispatched"` envelope alongside `model_id`, `complexity_source`, and `decision`.

## Policy Formula & Transitive Ranking

All cost and quality comparisons use exact `Decimal(str(...))` arithmetic with **no tolerance epsilon** relaxing budgets or quality thresholds:

```text
buffered_output_tokens = ceil(Decimal(output_tokens) * Decimal(output_growth_factor))
effective_min_quality  = max(request.min_quality, complexity_tier.min_quality)
effective_capabilities = union(request.required_capabilities, complexity_tier.required_capabilities)
estimated_cost         = (Decimal(input_tokens) * Decimal(input_price_per_1m) + Decimal(output_tokens) * Decimal(output_price_per_1m)) / 1,000,000
headroom_cost          = (Decimal(input_tokens) * Decimal(input_price_per_1m) + Decimal(buffered_output_tokens) * Decimal(output_price_per_1m)) / 1,000,000
effective_quality      = max(Decimal(0), Decimal(score) - Decimal(uncertainty_multiplier) * Decimal(margin))
```

Qualified models (those passing every gate) are ranked using a single transitive tuple sort key (a strict total order once unique `model_id`s are enforced):

1. Lowest exact `estimated_cost` (`Decimal`)
2. Lowest exact `headroom_cost` (`Decimal`)
3. Known `effective_quality` ahead of `None`, then highest exact `effective_quality` (`Decimal`)
4. Highest `context_limit`
5. Ascending lexicographical `model_id`

## Runnable Offline Example

Run the built-in offline demo with local mock adapters:

```bash
python3 router.py
```

Observed output:

```text
Policy: lcb-headroom-min-cost v1.2.0 (OFFLINE MOCK DEMO — ILLUSTRATIVE DATA)

=== Simple agent step (caller complexity='low') ===
  STATUS: dispatched | model=edge-tiny | complexity_source=caller | est=$0.000256 | headroom=$0.000280 | LCB=0.730
  RESPONSE: [mock-small-fast] handled prompt: Extract order_id and total from this receipt.
    excluded frontier-max: budget_exceeded
    excluded unverified-beta: missing_uncertainty_evidence

=== Medium agent step (caller complexity='medium', LCB filters noise) ===
  STATUS: dispatched | model=fast-balanced | complexity_source=caller | est=$0.000900 | headroom=$0.001000 | LCB=0.850
  RESPONSE: [mock-balanced] handled prompt: Extract structured line items with tax validation.
    excluded edge-tiny: quality_lcb_below_threshold
    excluded frontier-max: budget_exceeded
    excluded noisy-bargain: quality_lcb_below_threshold
    excluded unverified-beta: missing_uncertainty_evidence

=== Complex agent step (caller complexity='high', adds reasoning) ===
  STATUS: dispatched | model=mid-engineer | complexity_source=caller | est=$0.004320 | headroom=$0.004800 | LCB=0.900
  RESPONSE: [mock-reasoning] handled prompt: Reconcile conflicting clauses and extract obligations.
    excluded edge-tiny: missing_capability, quality_lcb_below_threshold
    excluded fast-balanced: missing_capability
    excluded frontier-max: budget_exceeded
    excluded long-reader: missing_capability
    excluded noisy-bargain: missing_capability, quality_lcb_below_threshold
    excluded unverified-beta: missing_uncertainty_evidence

=== Headroom squeeze (no_match — no adapter called) ===
  STATUS: no_match | adapter_called=False | No model satisfies all requirements (7 excluded). Constraints were not relaxed.
    excluded edge-tiny: quality_lcb_below_threshold
    excluded fast-balanced: budget_headroom_exceeded
    excluded frontier-max: budget_exceeded
    excluded long-reader: budget_exceeded
    excluded mid-engineer: budget_exceeded
    excluded noisy-bargain: quality_lcb_below_threshold
    excluded unverified-beta: missing_uncertainty_evidence

=== Missing adapter (selected mid-engineer, no fallback) ===
  STATUS: missing_adapter | selected=mid-engineer | adapter_called=False | No callable adapter registered for selected model "mid-engineer".

Mock adapter call counts: {'edge-tiny': 1, 'fast-balanced': 1, 'mid-engineer': 1}
```

## Integrating Caller-Supplied Real Model Adapters

Each adapter is a plain callable with signature:

```text
adapter(payload, decision) -> response
```

- `payload` is passed straight through untouched (e.g., messages, prompt text, tool schemas, temperature).
- `decision` is the full dictionary returned by `route_request(...)`, containing `selected`, `qualified`, `excluded`, `request_summary`, and `policy`.

Minimal provider-neutral integration pattern (replace the stubbed client call inside each adapter with your own SDK/HTTP client and credentials):

```python
from router import AgentStepRouter

catalog = [
    {
        "id": "small-model",
        "input_price_per_1m": 0.10,
        "output_price_per_1m": 0.40,
        "context_limit": 32_000,
        "capabilities": ["json_mode"],
        "quality": {"extraction": {"score": 0.80, "margin": 0.05}},
    },
    {
        "id": "reasoning-model",
        "input_price_per_1m": 1.50,
        "output_price_per_1m": 6.00,
        "context_limit": 128_000,
        "capabilities": ["json_mode", "reasoning"],
        "quality": {"extraction": {"score": 0.94, "margin": 0.03}},
    },
]

def call_small_model(payload, decision):
    # Replace with your own SDK or HTTP client call using your own credentials.
    raise NotImplementedError("Wire up your small-model client here")

def call_reasoning_model(payload, decision):
    # Replace with your own SDK or HTTP client call using your own credentials.
    raise NotImplementedError("Wire up your reasoning-model client here")

def optional_classifier(payload, request):
    # Only called when request["complexity"] is omitted/empty.
    # Return one of the keys in complexity_requirements ("low", "medium", "high").
    return "medium"

router = AgentStepRouter(
    catalog,
    adapters={
        "small-model": call_small_model,
        "reasoning-model": call_reasoning_model,
    },
    classifier=optional_classifier,  # optional; omit if complexity is always caller-supplied
)

outcome = router.run_step(
    {
        "task": "extraction",
        "complexity": "low",  # explicit caller-supplied complexity
        "input_tokens": 1_500,
        "output_tokens": 300,
        "max_cost": 0.01,
        "required_capabilities": ["json_mode"],
    },
    payload={"messages": [{"role": "user", "content": "Extract order_id."}]},
)
```

For selection without dispatch, call `router.route(request)` or `route_request(catalog, request, options=options)`.

### Optional Example: OpenAI SDK Responses API Adapter

`router.py` itself remains zero-dependency and provider-neutral. If your application already uses the optional `openai` SDK and supplies its own credentials (for example, `OPENAI_API_KEY`), you can wrap a caller-provided client using its documented Responses API (`client.responses.create` / `response.output_text`). No network call happens until you construct a real client and invoke `run_with_client(...)`:

```python
from router import AgentStepRouter


def make_openai_adapter(client, model_id):
    """Wrap a caller-provided OpenAI SDK client using the Responses API."""

    def call_model(payload, decision):
        response = client.responses.create(
            model=model_id,
            input=payload["input"],
        )
        return {
            "model": model_id,
            "output_text": response.output_text,
            "estimated_cost": decision["selected"]["estimated_cost"],
        }

    return call_model


# Replace placeholders with your chosen model IDs, verified vendor pricing,
# context limits, and measured task quality/uncertainty records.
SMALL_MODEL_ID = "<your-small-model-id>"
REASONING_MODEL_ID = "<your-reasoning-model-id>"

openai_catalog = [
    {
        "id": SMALL_MODEL_ID,
        "provider": "openai",
        "input_price_per_1m": 0.15,   # illustrative placeholder — not verified pricing
        "output_price_per_1m": 0.60,  # illustrative placeholder — not verified pricing
        "context_limit": 128_000,     # illustrative placeholder — verify for your model
        "capabilities": ["json_mode"],
        "quality": {
            "extraction": {"score": 0.80, "margin": 0.05},  # synthetic — replace with your eval
        },
    },
    {
        "id": REASONING_MODEL_ID,
        "provider": "openai",
        "input_price_per_1m": 2.00,   # illustrative placeholder — not verified pricing
        "output_price_per_1m": 8.00,  # illustrative placeholder — not verified pricing
        "context_limit": 128_000,     # illustrative placeholder — verify for your model
        "capabilities": ["json_mode", "reasoning"],
        "quality": {
            "extraction": {"score": 0.93, "margin": 0.03},  # synthetic — replace with your eval
        },
    },
]


def run_with_client(client):
    router = AgentStepRouter(
        openai_catalog,
        adapters={
            SMALL_MODEL_ID: make_openai_adapter(client, SMALL_MODEL_ID),
            REASONING_MODEL_ID: make_openai_adapter(client, REASONING_MODEL_ID),
        },
    )
    low_outcome = router.run_step(
        {
            "task": "extraction",
            "complexity": "low",
            "input_tokens": 1_000,
            "output_tokens": 200,
            "required_capabilities": ["json_mode"],
        },
        payload={"input": "Extract order_id from: Order #1234 shipped."},
    )
    high_outcome = router.run_step(
        {
            "task": "extraction",
            "complexity": "high",
            "input_tokens": 1_000,
            "output_tokens": 200,
            "required_capabilities": ["json_mode"],
        },
        payload={"input": "Reconcile conflicting refund clauses and extract obligations."},
    )
    return low_outcome, high_outcome


# Live usage (optional; integrator supplies `openai` SDK and credentials):
# from openai import OpenAI
# low_outcome, high_outcome = run_with_client(OpenAI())
```

This exact snippet is tested offline in `test_router.py` using a fake client object (no `openai` package or network access required).

## Returned Results & Error Handling

### `route_request` return dict

- `status`: `"selected"` or `"no_match"`
- `selected`: ranked #1 candidate dict when selected, else `None`
- `reason`: human-readable summary
- `candidates`: `qualified + excluded`
- `qualified`: eligible candidates sorted in exact ranking order (each assigned 1-based `rank`)
- `excluded`: ineligible candidates sorted by `model_id`, each with every failed check in `exclusions`
- `request_summary`: normalized request including effective `min_quality`, `required_capabilities`, and `buffered_output_tokens` (`None` on input error)
- `policy`: `{"name": "lcb-headroom-min-cost", "version": "1.2.0"}`
- `input_errors`: validation error strings (non-empty for invalid catalog/options/request or duplicate IDs)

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

No implicit retries, silent exception catching, or fallback calls occur:

- If a caller-supplied `adapter` raises an exception, it propagates directly.
- If a caller-supplied `classifier` raises an exception, it propagates directly.
- If `classifier` returns an invalid tier (not in `complexity_requirements`), `route_request` rejects it deterministically with `status="no_match"`, `adapter_called=False`, and `input_errors`.

## Running the Tests

```bash
python3 -m unittest -v test_router.py
```

Current status: **32 tests passing** (selection, missing evidence/margins, uncertainty filtering, constraints, duplicate IDs, exact `Decimal` budget/quality boundaries, headroom, transitive permutation invariance, caller-supplied complexity, optional classifier, dispatch, missing adapters, exception propagation, offline OpenAI Responses API adapter wiring, and HTML documentation checks).

## Limitations & Non-Claims

- **Illustrative data only:** bundled prices, limits, and quality records are synthetic examples.
- **No automatic complexity inference:** callers must supply `complexity` or provide their own `classifier` callback.
- **Estimates, not enforced spend caps:** `input_tokens` and `output_tokens` are caller-supplied estimates, and `max_cost` is checked only against estimated baseline and headroom costs—it is **not** a provider-side output or spend cap. Actual token usage and billing can differ, so the integrator must enforce hard output/spend limits in its adapter or provider settings as appropriate.
- **Capabilities filter only:** declared capability tags (such as `"json_mode"`) only filter model selection and do **not** automatically enable provider features; adapters must configure those parameters explicitly in the provider call.
- **No built-in SDKs, retries, fallbacks, or credentials:** adapter lifecycle, timeouts, retry policies, and fallback orchestration belong in the calling application.
- **Unmodeled operational factors:** latency, rate limits, prompt caching, batch discounts, streaming, tool loops, and privacy/data-residency rules are out of scope.
- **Simple linear heuristic:** `score - k * margin` is not a statistical guarantee unless supplied margins are calibrated for the target task distribution.
- **No novelty or savings claims:** no empirical benchmarks or measured production cost savings are reported.

## Related Work

- **RouteLLM** — <https://arxiv.org/abs/2406.18665> (prior work on learned LLM routing between stronger and weaker models; cited for context only, with no comparative evaluation).
- **UCCI** — <https://arxiv.org/abs/2605.18796> (cited as related work; no claims of verified novelty, replication, or measured improvement).
