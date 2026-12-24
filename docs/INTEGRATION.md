# Integration guide

[Selective Routing Algorithm](../README.md) · [Routing and release planning](../SELECTIVE_ROUTING.md)

Try a local example first. Use the approved map in your application to define one or two primary models and an optional reserve per task. The adapter examples below also show the original catalog-wide behaviour when the map is omitted.

## Quick Start (Offline)

From the repository root, with Python 3.10+:

```bash
python3 router.py
python3 -m unittest -v
```

The first command runs several mock steps and prints the selected model, estimated cost, and reasons other models were excluded. The second runs the offline tests. Neither needs third-party packages or credentials.

## Handle a request when no primary qualifies

Configure a fallback in trusted application settings. In this synthetic example,
C misses the quality floor. D needs $0.00800 after output headroom. A slower
reserve E needs $0.00600. It can take the first request. The second goes to a
local review list and the third proceeds normally.

```python
from demo.build import CATALOG, IDS, RESERVE, request
from router import AgentStepRouter

options = {
    "task_routes": {"coding": IDS[2:]},
    "task_fallbacks": {"coding": RESERVE["id"]},
}
catalog = [*CATALOG, RESERVE]
adapters = {m["id"]: lambda payload, decision: "mock result" for m in catalog}
app = AgentStepRouter(catalog, adapters, options=options)
review, completed = [], []
for job, limit in enumerate([0.00750, 0.00550, 0.00800]):
    result = app.run_step(dict(request("high"), max_cost=limit), payload=job)
    if result["status"] == "dispatched":
        completed.append((job, result["model_id"]))
    elif result["decision"]["next_action"] == "review":
        review.append(job)
    else:
        raise ValueError(result["error"])  # configuration or adapter problem

assert completed == [(0, "reserve-e"), (2, "frontier-max")]
assert review == [1]
```

The router makes no queue writes. Replace the local list with your own review
process. A reserve cannot override a request allowlist, required quality,
capabilities, context, output, cost or latency limits. An absent reserve mapping
sends an otherwise valid miss directly to review. A configured but unknown ID
is a configuration error.

## Start with an approved map

Run this from the repository root. For each coding request the router checks the two approved models against the requested tier. Changing the task to one that is absent from the map produces `no_match`.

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

In production, use your own task evidence, versioned IDs and approved configuration. [Generate and validate a proposal](../SELECTIVE_ROUTING.md#integration) before deployment.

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

If no model qualifies after the fallback check, handle `no_match` using the decision’s `next_action`. If the selected model has no registered adapter, it is `missing_adapter`; the router does not try another model. Adapter exceptions propagate to your application.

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

## Verify the integration

The [API reference](API.md) describes the error cases. The [architecture guide](ARCHITECTURE.md) shows which callbacks can run on each path.

## Running the Tests

```bash
python3 -m unittest -v
```

The full suite covers selective routing and the original router (selection, missing evidence/margins, uncertainty filtering, constraints, duplicate IDs, exact `Decimal` budget/quality boundaries, headroom, optional latency limits & missing-latency exclusion, caller allowlists, cached-input pricing & conservative fallback, backwards compatibility, transitive permutation invariance, caller-supplied complexity, optional classifier, dispatch, missing adapters, exception propagation, offline OpenAI Responses API adapter wiring, and HTML documentation checks).

<details>
<summary>Full output from the offline routing demo</summary>

## Runnable Offline Example

Run the built-in offline demo with local mock adapters:

```bash
python3 router.py
```

Observed output:

```text
Policy: lcb-headroom-min-cost v1.5.0 (OFFLINE MOCK DEMO — ILLUSTRATIVE DATA)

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

</details>
