# Selective model routing for AI workflows

Should a router choose between four models for every step of an AI workflow? Each extra model you support for a task adds another combination to validate when its prompt or model changes.

This Python toolkit helps you **keep stable tasks on one model and add a second model where it pays off**. It compares the cost of a pair with the best fixed model that meets the same requirements. It also shows which combinations need testing before release. You approve the routing map explicitly.

[Try the offline simulator](#try-the-offline-simulator) · [Integration and release guide](SELECTIVE_ROUTING.md) · [Runtime API](#public-api-overview) · [Model adapters](#integrating-caller-supplied-real-model-adapters)

![Offline simulator showing three fixed tasks and a choice between two models for coding. The five highlighted pairs require 500 component runs.](demo/preview.png)

## Try the offline simulator

Use Python 3.10+ from the repository root. No installation, credentials, server or network access required.

```bash
python3 -m demo.build
```

Open the printed file URL in a browser. Move **monthly coding requests** from 100,000 to 10,000. The best choice switches from two models to one. Reset and choose **Model C upgraded** to see which combinations need fresh evidence.

The simulator runs the Python planner at build time. Its 343 workload scenarios use synthetic scores, prices and traffic. The browser displays the results locally. Change the scenario ranges in [demo/build.py](demo/build.py) and rebuild to explore other assumptions. For your own models, use the planner API directly.

## What changes at sign-off?

Suppose a workflow runs four tasks once each. Each eligible task–model pair has 100 component cases. Model C handles routine coding and D handles difficult coding. The other three tasks each have one approved model.

| Design | Supported pairs | Possible assignments¹ | Initial runs | Rewrite coding prompt | Rewrite summary prompt |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixed per task | 4 | 1 | 400 | 100 | 100 |
| **Selective for coding** | **5** | **2** | **500** | **200** | **100** |
| Any of four models per task | 16 | 256 | 1,600 | 400 | 400 |

¹ The assignment count is an upper bound. Some combinations may be unreachable. Test counts cover individual components only. They exclude initial model discovery, routing tests, workflow regression and review time.

### How a second model earns its place

```mermaid
flowchart TD
    A["Replay representative requests using existing evidence"] --> B{"Does one model cover every case?"}
    B -->|Yes| C{"Does a pair save money after extra costs?"}
    C -->|No| D["Propose a fixed assignment"]
    C -->|Yes| E["Propose two models"]
    B -->|No| F{"Can a pair cover every case?"}
    F -->|Yes| E
    F -->|No| G["Report the coverage gap"]
    D --> H["Validate on held-out workflows and approve the map"]
    E --> H
```

In the example, 90,000 routine and 10,000 complex coding requests cost **$720** on the best fixed model. The pair costs **$266.40** in estimated inference plus **$200** in additional monthly evaluation and maintenance. The estimated difference is **$253.60 per month**. At 10,000 requests with the same mix, adding the second model costs **$154.64 more**. All figures are illustrative.

## Use selective routing

```python
from router import ILLUSTRATIVE_CATALOG, route_request
from routing_plan import evaluation_plan

routes = {
    "extraction": ["edge-tiny"],
    "summarization": ["fast-balanced"],
    "reasoning": ["mid-engineer"],
    "coding": ["mid-engineer", "frontier-max"],
}
for tier in ("medium", "high"):
    request = dict(task="coding", complexity=tier, input_tokens=1000, output_tokens=200)
    decision = route_request(ILLUSTRATIVE_CATALOG, request, {"task_routes": routes})
    print(tier, decision["selected"]["model_id"] if decision["selected"] else "no match")

print(evaluation_plan(routes, cases_per_pair=100)["component_runs"])
# medium mid-engineer
# high frontier-max
# 500
```

Pass the same options to `dispatch_step` or `AgentStepRouter` to invoke your own adapters. With `task_routes`, the router accepts only approved tasks with a quality floor and task evidence. Missing approvals fail closed. An incoming allowlist can narrow the approved models. Omitting `task_routes` preserves the original catalog-wide behaviour.

See [how to generate a proposal, scope retests and handle model retirements](SELECTIVE_ROUTING.md#integration). The optimizer and release planner run offline. Your production application only needs `router.py` and its approved configuration.

---

## Quick Start (Offline)

From the repository root, with Python 3.10+:

```bash
python3 router.py
python3 -m unittest -v
```

The first command runs several mock steps and prints the selected model, estimated cost, and reasons other models were excluded. The second runs the offline tests. Neither needs third-party packages or credentials.

## Small Working Example

Save this as `example.py` beside `router.py`, then run `python3 example.py`. It routes one simple step and calls a local function—not an AI service:

```python
from router import AgentStepRouter, ILLUSTRATIVE_CATALOG


def mock_adapter(payload: str, decision: dict) -> str:
    # Echo the input locally; this is not a model call or real extraction.
    return f"Mock received: {payload}"


router = AgentStepRouter(
    ILLUSTRATIVE_CATALOG,  # synthetic models, prices, and quality scores
    adapters={model["id"]: mock_adapter for model in ILLUSTRATIVE_CATALOG},
)
outcome = router.run_step(
    {
        "task": "extraction",
        "complexity": "low",
        "input_tokens": 1_000,
        "output_tokens": 200,
    },
    payload="Order #1234 shipped.",
)
print(outcome["status"], outcome["model_id"])
print(outcome["response"])
```

Expected output:

```text
dispatched edge-tiny
Mock received: Order #1234 shipped.
```

- **Catalog:** the available models and the estimates used to compare them.
- **Request:** the task, caller-supplied difficulty, and estimated token counts used for selection. These counts are not calculated from the payload.
- **Payload:** the actual input passed unchanged to the selected adapter.
- **Outcome:** the dispatch status, selected model, adapter response, and selection diagnostics.

If no model qualifies, the result is `no_match` and no adapter runs. If the selected model has no registered adapter, it is `missing_adapter`; the router does not try another model. Adapter exceptions propagate to your application.

## Where to Go Next

- [Connect real models](#integrating-caller-supplied-real-model-adapters) when you are ready to replace mocks.
- [Understand the limits](#limitations--non-claims) before using estimates in production.
- [See the dispatch diagram](#architecture--dispatch-flow) for the execution flow.
- [Look up API calls](#public-api-overview), [input fields](#configuration--inputs), or [result fields](#returned-results--error-handling) in the reference below.

## Integrating Caller-Supplied Real Model Adapters

To connect a real model:

1. Replace the illustrative catalog with your model IDs, verified prices and limits, and measured task-quality evidence.
2. Register a callable under each catalog model ID. Keep SDK clients and credentials inside your application.
3. Enforce provider output limits, timeouts, and any retry policy in your adapter or calling application. Capability tags only filter selection; they do not enable provider features.
4. Handle `dispatched`, `no_match`, and `missing_adapter`, and catch adapter exceptions where appropriate.

Each adapter is a plain callable with signature:

```text
adapter(payload, decision) -> response
```

- `payload` is passed straight through untouched (e.g., messages, prompt text, tool schemas, temperature).
- `decision` is the full dictionary returned by `route_request(...)`, containing `selected`, `qualified`, `excluded`, `request_summary`, and `policy`.

Integration template, not a runnable mock: the functions below intentionally raise `NotImplementedError` until you replace them with your own SDK/HTTP calls. All catalog values here are illustrative.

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

The example does not configure JSON output or enforce output/spend limits; your adapter must supply the relevant provider parameters. Declaring `json_mode` in the catalog does not enable it.

This exact snippet is tested offline in `test_router.py` using a fake client object (no `openai` package or network access required).

## Limitations & Non-Claims

- **Illustrative data only:** bundled prices, latency estimates, limits, and quality records are synthetic examples.
- **No automatic complexity inference:** callers must supply `complexity` or provide their own `classifier` callback.
- **Estimates, not enforced limits or guarantees:** `input_tokens`, `cached_input_tokens`, `output_tokens`, and `estimated_latency_ms` are caller-supplied estimates. `max_cost` and `max_latency_ms` filter only against those estimates—they are **not** enforced provider-side output, spend, or SLA caps. Actual usage, billing, and elapsed latency can differ; the integrator must enforce hard limits in its adapter or provider settings as appropriate.
- **Allowlist is caller-controlled, not automatic governance:** `allowed_model_ids` lets the caller restrict eligible models for sensitive or critical steps; `router.py` does not detect sensitivity, PII, or compliance requirements automatically.
- **Capabilities filter only:** declared capability tags (such as `"json_mode"`) only filter model selection and do **not** automatically enable provider features; adapters must configure those parameters explicitly in the provider call.
- **No built-in SDKs, retries, fallbacks, compression, or caching:** adapter lifecycle, timeouts, retry/escalation policies, prompt compression, and caching belong in the calling application.
- **Unmodeled operational factors:** rate limits, cache write surcharges, batch discounts, streaming, tool loops, and privacy/data-residency enforcement are out of scope.
- **Simple linear heuristic:** `score - k * margin` is not a statistical guarantee unless supplied margins are calibrated for the target task distribution.
- **No novelty, correctness, savings, or optimality claims:** no empirical benchmarks, measured production savings, or global optimality guarantees are claimed.

## Repository Contents

- `router.py` — Reusable routing and dispatch module (`route_request`, `dispatch_step`, `AgentStepRouter`), helper utilities (`compute_buffered_output_tokens`, `estimate_cost`, `format_cost`), `DEFAULT_COMPLEXITY_REQUIREMENTS`, `DEFAULT_OPTIONS`, `ILLUSTRATIVE_CATALOG`, and a runnable offline mock-adapter demo.
- `routing_plan.py` — Offline model comparison and component regression planning.
- `demo/` — Simulator builder, HTML template and example screenshot.
- `test_selective.py` — Selective routing, workload replay, release scope and demo tests.
- `test_router.py` — Focused `unittest` suite (52 tests) covering selection, missing evidence, uncertainty margins, constraints, duplicate IDs, headroom, optional latency, allowlists, cached-input pricing, backwards compatibility, transitive tie-breaking, complexity tiers, optional classifier behavior, adapter dispatch, error propagation, offline OpenAI adapter wiring, and HTML documentation checks.
- `index.html` — Standalone static HTML documentation (no JavaScript router).
- `README.md` — Practical setup, configuration, adapter integration, and API guide.

## Environment Reference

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
| `complexity_requirements` | `DEFAULT_COMPLEXITY_REQUIREMENTS` | Non-empty dict overriding tier definitions. |

The entire complexity map is validated before request processing, including unused tiers. Keys must be nonempty strings (not whitespace-only), and each tier must be a dict containing only `min_quality` and/or `required_capabilities`. Unknown keys (including typos) are rejected. Non-`None` `min_quality` values must be finite numbers in `[0, 1]` (not booleans); non-`None` `required_capabilities` must be lists/tuples of nonempty, non-whitespace strings. Both fields may be omitted or `None`; empty capability sequences are valid. Malformed configuration returns `no_match` with `input_errors`, without invoking an adapter or mutating caller inputs.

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
    Route["route_request: validate options, unique trimmed IDs, request; apply task routes and qualification gates; rank by exact Decimal key"]
    Qualified{"status == selected?"}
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
    Route --> Qualified
    Qualified -- "No" --> NoMatch
    Qualified -- "Yes" --> HasAdapter
    HasAdapter -- "No" --> MissingAdapter
    HasAdapter -- "Yes" --> Invoke
    Invoke -- "Raises" --> AdapterErr
    Invoke -- "Returns value" --> Dispatched
```

**Flow summary (text):**

1. **Validation & complexity source:** Routing validation runs first; input errors return without invoking the classifier. A valid no-match result is not an input error. If the caller provides a non-empty `complexity` on a valid `request` dict, it is used directly (`complexity_source="caller"`). Otherwise, if a `classifier` callable was provided (and `request` is a dict), `classifier(payload, request)` runs once with the original request, then the returned complexity is added to a shallow copy for routing (`complexity_source="classifier"`); any exception raised by the classifier propagates directly. With neither, `complexity_source` is `"none"`.
2. **Selection & qualification (`route_request`):** Validates `options`, `catalog` (including unique trimmed model IDs), and `request`; evaluates models within the configured task pool (the entire catalog by default); and ranks qualified models with the transitive exact `Decimal` tuple key.
3. **No-match path:** If validation fails, no model qualifies, or a classifier returns an invalid, empty, or unknown tier, `dispatch_step` returns `status="no_match"` with `adapter_called=False`, `response=None`, and full diagnostics in `decision`. No adapter is invoked.
4. **Adapter check:** If a model is selected, `dispatch_step` checks that `adapters` is a `Mapping` with a callable registered under `model_id`. If not, it returns `status="missing_adapter"` with `adapter_called=False` and does **not** fall back to another model.
5. **Single dispatch:** Otherwise `adapter(payload, decision)` is invoked exactly once. Any exception propagates directly to the caller (no retries or implicit fallback); a returned value is wrapped in the `status="dispatched"` envelope alongside `model_id`, `complexity_source`, and `decision`.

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

## Returned Results & Error Handling

### `route_request` return dict

- `status`: `"selected"` or `"no_match"`
- `selected`: ranked #1 candidate dict when selected, else `None`
- `reason`: human-readable summary
- `candidates`: `qualified + excluded`
- `qualified`: eligible candidates sorted in exact ranking order (each assigned 1-based `rank`)
- `excluded`: ineligible candidates sorted by `model_id`, each with every failed check in `exclusions`
- `request_summary`: normalized request including effective `min_quality`, `required_capabilities`, and `buffered_output_tokens` (`None` on input error)
- `policy`: `{"name": "lcb-headroom-min-cost", "version": "1.4.0"}`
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

No implicit retries, silent exception catching, or fallback calls occur:

- If a caller-supplied `adapter` raises an exception, it propagates directly.
- If a caller-supplied `classifier` raises an exception, it propagates directly.
- If `classifier` returns an invalid, empty, or unknown tier, `dispatch_step` returns `status="no_match"`, `adapter_called=False`, and a classifier diagnostic in `decision["input_errors"]`. Malformed requests/options are rejected before invoking the classifier.

## Runnable Offline Example

Run the built-in offline demo with local mock adapters:

```bash
python3 router.py
```

Observed output:

```text
Policy: lcb-headroom-min-cost v1.4.0 (OFFLINE MOCK DEMO — ILLUSTRATIVE DATA)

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

=== Latency cap + allowlist + cached input tokens (long-reader beats mid-engineer) ===
  STATUS: dispatched | model=long-reader | complexity_source=caller | est=$0.008400 | headroom=$0.008800 | LCB=0.890
  RESPONSE: [mock-long-context] handled prompt: Summarize repeated policy context within 2.5s budget.
    excluded edge-tiny: not_in_allowlist, context_limit_exceeded, quality_lcb_below_threshold
    excluded fast-balanced: not_in_allowlist
    excluded frontier-max: not_in_allowlist, latency_limit_exceeded
    excluded noisy-bargain: not_in_allowlist, quality_lcb_below_threshold
    excluded unverified-beta: missing_latency_estimate, missing_quality_evidence

=== Missing adapter (selected mid-engineer, no fallback) ===
  STATUS: missing_adapter | selected=mid-engineer | adapter_called=False | No callable adapter registered for selected model "mid-engineer".

Mock adapter call counts: {'edge-tiny': 1, 'fast-balanced': 1, 'mid-engineer': 1, 'long-reader': 1}
```

## Running the Tests

```bash
python3 -m unittest -v
```

The full suite covers selective routing and the original router (selection, missing evidence/margins, uncertainty filtering, constraints, duplicate IDs, exact `Decimal` budget/quality boundaries, headroom, optional latency limits & missing-latency exclusion, caller allowlists, cached-input pricing & conservative fallback, backwards compatibility, transitive permutation invariance, caller-supplied complexity, optional classifier, dispatch, missing adapters, exception propagation, offline OpenAI Responses API adapter wiring, and HTML documentation checks).

## Measuring Full-Route Token Economics (Paired Workloads)

Single-call estimated cost is only a narrow routing signal. To evaluate whether a routing policy actually helps your application, compare it against a fixed baseline (e.g., always using your strongest eligible model) on the **same paired workload**:

- **Cost per accepted result:** sum actual billed cost across *all* attempts required to reach an accepted answer, divided by the number of accepted results—not the price of the cheapest single call.
- **Actual provider token usage:** record billed uncached input tokens, cached input tokens (and actual cache hits/writes), and output tokens returned by the provider response metadata for every step.
- **Retries, escalations, and failure handling:** include every failed attempt, retry, schema repair, or escalation call triggered by your agent loop.
- **Elapsed wall-clock latency:** measure end-to-end step and task time (including queueing, retries, and escalations), not just a static per-model `estimated_latency_ms`.
- **Reviewer / human effort:** track manual review, correction, or re-run time when outputs fail acceptance criteria.

Retries, escalation/fallback, prompt compression, and provider-side caching are **integrator choices** executed outside `router.py`; log them explicitly in your adapters and evaluation harness.


### Optional Caller-Side Usage Record & Paired Evaluation

This is an offline, **synthetic** illustration, not built-in telemetry. Keep one record per attempt, including failures, retries, and escalations. Estimates belong in separate fields; populate actual usage/cost only from provider metadata or reconciled billing. Unavailable actuals stay `None`, never zero or an estimate. A failed call can still incur charges.

```python
# One synthetic attempt record owned by the calling application.
usage_record = {
    "case_id": "A", "policy": "router", "attempt": 1, "status": "failed",
    "estimated_input_tokens": 100, "estimated_cost_usd": 0.01,
    "actual_uncached_input_tokens": None, "actual_cached_input_tokens": None,
    "actual_output_tokens": None, "actual_cost_usd": None,
}

# Same paired cases and acceptance criteria for both policies.
# Each tuple is (final outcome accepted, actual costs of ALL attempts).
# Every cost below is synthetic; None means unavailable, not free.
paired = {
    "baseline": {"A": (True, [0.02]), "B": (False, [0.02])},
    "router": {"A": (True, [None, 0.01]), "B": (False, [0.01])},
}
workload = {"A", "B"}
for policy, outcomes in paired.items():
    assert set(outcomes) == workload  # never drop failed/unroutable cases
    accepted = sum(ok for ok, costs in outcomes.values())
    costs = [cost for ok, attempts in outcomes.values() for cost in attempts]
    known = [cost for cost in costs if cost is not None]
    total_actual = sum(known) if len(known) == len(costs) else None
    per_accepted = (
        total_actual / accepted if total_actual is not None and accepted else None
    )
    print(policy, {
        "attempts": len(costs),
        "acceptance_rate": accepted / len(workload),
        "evaluation_coverage": len(outcomes) / len(workload),
        "actual_cost_coverage": len(known) / len(costs) if costs else None,
        "cost_per_accepted_usd": per_accepted,
    })
```

Here both acceptance rates are `0.5` and evaluation coverage is `1.0`. Baseline cost per accepted outcome is `$0.04`, including the rejected case. Router cost per accepted outcome remains unknown because one failed attempt has unknown cost (cost coverage `2/3`). No savings comparison is justified. Record unroutable cases as unaccepted outcomes with no provider attempts; separately include any classifier or other billed calls in the attempt costs.

## Related Work

- **RouteLLM** — <https://arxiv.org/abs/2406.18665> (prior work on learned LLM routing between stronger and weaker models; cited for context only, with no comparative evaluation).
- **UCCI** — <https://arxiv.org/abs/2605.18796> (cited as related work; no claims of verified novelty, replication, or measured improvement).
