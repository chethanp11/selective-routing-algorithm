"""Provider-neutral LLM step router and dispatcher for agentic AI applications.

Routes low-effort agent steps to smaller, cheaper qualifying models and harder
steps to more capable models, then dispatches each selected step to a
caller-supplied adapter callable.

Policy: LCB + Headroom Min-Cost (`lcb-headroom-min-cost`)
1. Task complexity is explicit and caller-supplied per agent step unless the
   caller supplies a `classifier` callable; complexity is never inferred here.
2. Qualify models against catalog validity (including unique model IDs),
   complexity eligibility, capabilities, context/output limits with output-growth
   headroom, quality evidence with an uncertainty margin (lower confidence bound),
   and budget headroom.
3. Choose the lowest exact estimated baseline cost deterministically using a
   strict, transitive tuple sort key. Collect every exclusion reason and return
   ``status="no_match"`` rather than silently relaxing constraints.

Optional options["task_routes"] limits a task to one fixed model or two
approved peers. An optional task_fallbacks entry names one separately approved
reserve, checked only if no primary qualifies. All request limits still apply.
Selective routing requires task-specific evidence and an effective quality floor.

Dispatch guarantees:
- No live provider calls, credentials, external dependencies, implicit fallback,
  or automatic retries.
- Missing adapters and ``no_match`` decisions never invoke any model callable.
- Exceptions raised by caller-supplied adapters or classifiers propagate directly.

All values in ``ILLUSTRATIVE_CATALOG`` are synthetic examples for demonstration
only — not live provider pricing or verified benchmark scores.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal
import math
from typing import Any

POLICY_NAME = "lcb-headroom-min-cost"
POLICY_VERSION = "1.5.0"

DEFAULT_COMPLEXITY_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "low": {"min_quality": 0.70, "required_capabilities": ()},
    "medium": {"min_quality": 0.78, "required_capabilities": ()},
    "high": {"min_quality": 0.85, "required_capabilities": ("reasoning",)},
}

DEFAULT_OPTIONS: dict[str, Any] = {
    "default_output_growth_factor": 1.25,
    "default_uncertainty_multiplier": 1.0,
    "require_quality_evidence": False,
    "complexity_requirements": DEFAULT_COMPLEXITY_REQUIREMENTS,
}

# Synthetic, illustrative catalog ONLY — not vendor pricing or real benchmarks.
ILLUSTRATIVE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "edge-tiny",
        "provider": "illustrative-a",
        "input_price_per_1m": 0.08,
        "cached_input_price_per_1m": 0.04,
        "output_price_per_1m": 0.24,
        "estimated_latency_ms": 350,
        "context_limit": 16_000,
        "max_output_tokens": 4_096,
        "capabilities": ["json_mode"],
        "enabled": True,
        "quality": {
            "extraction": {"score": 0.78, "margin": 0.05},  # LCB = 0.73
            "summarization": {"score": 0.71, "margin": 0.06},  # LCB = 0.65
            "coding": {"score": 0.56, "margin": 0.07},  # LCB = 0.49
            "reasoning": {"score": 0.50, "margin": 0.08},  # LCB = 0.42
        },
    },
    {
        "id": "noisy-bargain",
        "provider": "illustrative-c",
        "input_price_per_1m": 0.18,
        # cached_input_price_per_1m intentionally omitted (falls back conservatively to input price).
        "output_price_per_1m": 0.75,
        "estimated_latency_ms": 500,
        "context_limit": 32_000,
        "max_output_tokens": 4_096,
        "capabilities": ["json_mode", "tool_calling"],
        "enabled": True,
        "quality": {
            "extraction": {"score": 0.86, "margin": 0.11},  # LCB = 0.75
            "summarization": {"score": 0.85, "margin": 0.12},  # LCB = 0.73
            "coding": {"score": 0.80, "margin": 0.13},  # LCB = 0.67
            "reasoning": {"score": 0.74, "margin": 0.14},  # LCB = 0.60
        },
    },
    {
        "id": "fast-balanced",
        "provider": "illustrative-b",
        "input_price_per_1m": 0.25,
        "cached_input_price_per_1m": 0.10,
        "output_price_per_1m": 1.00,
        "estimated_latency_ms": 700,
        "context_limit": 64_000,
        "max_output_tokens": 8_192,
        "capabilities": ["json_mode", "tool_calling"],
        "enabled": True,
        "quality": {
            "extraction": {"score": 0.89, "margin": 0.04},  # LCB = 0.85
            "summarization": {"score": 0.84, "margin": 0.04},  # LCB = 0.80
            "coding": {"score": 0.78, "margin": 0.05},  # LCB = 0.73
            "reasoning": {"score": 0.70, "margin": 0.06},  # LCB = 0.64
        },
    },
    {
        "id": "long-reader",
        "provider": "illustrative-d",
        "input_price_per_1m": 0.90,
        "cached_input_price_per_1m": 0.20,
        "output_price_per_1m": 3.20,
        "estimated_latency_ms": 2_400,
        "context_limit": 500_000,
        "max_output_tokens": 16_384,
        "capabilities": ["json_mode", "long_context", "vision"],
        "enabled": True,
        "quality": {
            "extraction": {"score": 0.90, "margin": 0.04},  # LCB = 0.86
            "summarization": {"score": 0.92, "margin": 0.03},  # LCB = 0.89
            "coding": {"score": 0.79, "margin": 0.05},  # LCB = 0.74
            "reasoning": {"score": 0.77, "margin": 0.05},  # LCB = 0.72
        },
    },
    {
        "id": "mid-engineer",
        "provider": "illustrative-a",
        "input_price_per_1m": 1.20,
        "cached_input_price_per_1m": 0.30,
        "output_price_per_1m": 4.80,
        "estimated_latency_ms": 1_800,
        "context_limit": 128_000,
        "max_output_tokens": 16_384,
        "capabilities": ["json_mode", "tool_calling", "vision", "reasoning"],
        "enabled": True,
        "quality": {
            "extraction": {"score": 0.93, "margin": 0.03},  # LCB = 0.90
            "summarization": {"score": 0.90, "margin": 0.03},  # LCB = 0.87
            "coding": {"score": 0.87, "margin": 0.04},  # LCB = 0.83
            "reasoning": {"score": 0.84, "margin": 0.04},  # LCB = 0.80
        },
    },
    {
        "id": "frontier-max",
        "provider": "illustrative-b",
        "input_price_per_1m": 4.00,
        "cached_input_price_per_1m": 1.00,
        "output_price_per_1m": 16.00,
        "estimated_latency_ms": 4_200,
        "context_limit": 200_000,
        "max_output_tokens": 32_768,
        "capabilities": [
            "json_mode",
            "tool_calling",
            "vision",
            "long_context",
            "reasoning",
        ],
        "enabled": True,
        "quality": {
            "extraction": {"score": 0.96, "margin": 0.02},  # LCB = 0.94
            "summarization": {"score": 0.94, "margin": 0.02},  # LCB = 0.92
            "coding": {"score": 0.93, "margin": 0.02},  # LCB = 0.91
            "reasoning": {"score": 0.92, "margin": 0.02},  # LCB = 0.90
        },
    },
    {
        "id": "unverified-beta",
        "provider": "illustrative-c",
        "input_price_per_1m": 0.10,
        "output_price_per_1m": 0.30,
        # estimated_latency_ms intentionally omitted to demonstrate fail-closed latency checks.
        "context_limit": 128_000,
        "max_output_tokens": 8_192,
        "capabilities": ["json_mode", "tool_calling", "reasoning"],
        "enabled": True,
        "quality": {
            # Margin intentionally omitted to demonstrate missing uncertainty exclusion.
            "extraction": {"score": 0.88},
        },
    },
]


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _dedupe_strings(items: list[str] | tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        trimmed = item.strip()
        if trimmed not in seen:
            seen.add(trimmed)
            result.append(trimmed)
    return result


_ONE_MILLION = Decimal(1_000_000)


def _to_decimal(value: int | float) -> Decimal:
    return Decimal(str(value))


def compute_buffered_output_tokens(output_tokens: int | float, output_growth_factor: int | float) -> int:
    """Compute output tokens with growth headroom using Decimal to avoid float artifacts."""
    scaled = _to_decimal(output_tokens) * _to_decimal(output_growth_factor)
    return math.ceil(scaled)


def _exact_cost(
    input_tokens: int | float,
    output_tokens: int | float,
    input_price_per_1m: int | float,
    output_price_per_1m: int | float,
    *,
    cached_input_tokens: int | float = 0,
    cached_input_price_per_1m: int | float | None = None,
) -> Decimal:
    input_dec = _to_decimal(input_tokens)
    cached_dec = _to_decimal(cached_input_tokens)
    uncached_dec = input_dec - cached_dec
    in_price = _to_decimal(input_price_per_1m)
    cached_price = (
        _to_decimal(cached_input_price_per_1m)
        if cached_input_price_per_1m is not None
        else in_price
    )
    return (
        uncached_dec * in_price
        + cached_dec * cached_price
        + _to_decimal(output_tokens) * _to_decimal(output_price_per_1m)
    ) / _ONE_MILLION


def estimate_cost(
    input_tokens: int | float,
    output_tokens: int | float,
    input_price_per_1m: int | float,
    output_price_per_1m: int | float,
    *,
    cached_input_tokens: int | float = 0,
    cached_input_price_per_1m: int | float | None = None,
) -> float:
    """Estimate request cost from token counts and per-1M-token prices.

    ``cached_input_tokens`` is treated as a subset of ``input_tokens`` (never
    double-counted). If ``cached_input_price_per_1m`` is omitted, cached input
    tokens are conservatively billed at ``input_price_per_1m``.
    """
    return float(
        _exact_cost(
            input_tokens,
            output_tokens,
            input_price_per_1m,
            output_price_per_1m,
            cached_input_tokens=cached_input_tokens,
            cached_input_price_per_1m=cached_input_price_per_1m,
        )
    )


def format_cost(cost: float | None) -> str:
    """Format a cost value for human-readable diagnostics."""
    if cost is None or not _is_finite_number(cost):
        return "—"
    if cost == 0:
        return "$0.000000"
    if cost < 0.01:
        return f"${cost:.6f}"
    return f"${cost:.4f}"


def _no_match_result(
    reason: str,
    policy: dict[str, str],
    input_errors: list[str],
) -> dict[str, Any]:
    return {
        "status": "no_match",
        "next_action": "check_inputs",
        "selected": None,
        "reason": reason,
        "candidates": [],
        "qualified": [],
        "excluded": [],
        "request_summary": None,
        "policy": policy,
        "input_errors": input_errors,
    }


def _validate_complexity_requirements(requirements: Any) -> list[str]:
    """Validate every tier without normalizing or mutating caller configuration."""
    path = "options.complexity_requirements"
    if not isinstance(requirements, dict) or not requirements:
        return [f"{path} must be a non-empty dict."]

    errors: list[str] = []
    for name, tier in requirements.items():
        tier_path = f"{path}[{name!r}]"
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{tier_path} key must be a non-empty string.")
        if not isinstance(tier, dict):
            errors.append(f"{tier_path} must be a dict.")
            continue

        for key in tier:
            if key not in ("min_quality", "required_capabilities"):
                errors.append(f"{tier_path} has unrecognized field {key!r}.")

        floor = tier.get("min_quality")
        if floor is not None and (
            not _is_finite_number(floor) or floor < 0 or floor > 1
        ):
            errors.append(f"{tier_path}.min_quality must be a finite number in [0, 1] when provided.")

        capabilities = tier.get("required_capabilities")
        if capabilities is not None and (
            not isinstance(capabilities, (list, tuple))
            or not all(isinstance(cap, str) and cap.strip() for cap in capabilities)
        ):
            errors.append(
                f"{tier_path}.required_capabilities must be a list/tuple of non-empty strings when provided."
            )
    return errors


def _validate_request(
    request: Any,
    opts: dict[str, Any],
) -> tuple[list[str], dict[str, Any] | None]:
    errors: list[str] = []
    if not isinstance(request, dict):
        return ["request must be a dict."], None

    input_tokens = request.get("input_tokens")
    output_tokens = request.get("output_tokens")
    if not _is_finite_number(input_tokens) or input_tokens < 0:
        errors.append("request.input_tokens must be a finite number >= 0.")
    if not _is_finite_number(output_tokens) or output_tokens < 0:
        errors.append("request.output_tokens must be a finite number >= 0.")

    raw_cached_input = request.get("cached_input_tokens")
    cached_input_tokens: int | float = 0 if raw_cached_input is None else raw_cached_input
    if not _is_finite_number(cached_input_tokens) or cached_input_tokens < 0:
        errors.append("request.cached_input_tokens must be a finite number >= 0 when provided.")
    elif (
        _is_finite_number(input_tokens)
        and input_tokens >= 0
        and _to_decimal(cached_input_tokens) > _to_decimal(input_tokens)
    ):
        errors.append("request.cached_input_tokens must be <= request.input_tokens.")

    max_latency_ms = request.get("max_latency_ms")
    if max_latency_ms is not None and (not _is_finite_number(max_latency_ms) or max_latency_ms < 0):
        errors.append("request.max_latency_ms must be a finite number >= 0 when provided.")

    raw_allowed_ids = request.get("allowed_model_ids")
    allowed_model_ids: list[str] | None
    if raw_allowed_ids is None:
        allowed_model_ids = None
    elif isinstance(raw_allowed_ids, (list, tuple)) and all(
        isinstance(model_id, str) and model_id.strip() for model_id in raw_allowed_ids
    ):
        allowed_model_ids = _dedupe_strings(raw_allowed_ids)
    else:
        allowed_model_ids = None
        errors.append("request.allowed_model_ids must be a list/tuple of non-empty strings when provided.")

    output_growth_factor = request.get("output_growth_factor")
    if output_growth_factor is None:
        output_growth_factor = opts["default_output_growth_factor"]
    if not _is_finite_number(output_growth_factor) or output_growth_factor < 1:
        errors.append("request.output_growth_factor must be a finite number >= 1.")

    max_cost = request.get("max_cost")
    if max_cost is not None and (not _is_finite_number(max_cost) or max_cost < 0):
        errors.append("request.max_cost must be a finite number >= 0 when provided.")

    min_quality = request.get("min_quality")
    if min_quality is not None and (
        not _is_finite_number(min_quality) or min_quality < 0 or min_quality > 1
    ):
        errors.append("request.min_quality must be a finite number in [0, 1] when provided.")

    uncertainty_multiplier = request.get("uncertainty_multiplier")
    if uncertainty_multiplier is None:
        uncertainty_multiplier = opts["default_uncertainty_multiplier"]
    if not _is_finite_number(uncertainty_multiplier) or uncertainty_multiplier < 0:
        errors.append("request.uncertainty_multiplier must be a finite number >= 0.")

    raw_caps = request.get("required_capabilities")
    if raw_caps is None:
        required_capabilities: list[str] = []
    elif isinstance(raw_caps, (list, tuple)) and all(
        isinstance(cap, str) and cap.strip() for cap in raw_caps
    ):
        required_capabilities = list(raw_caps)
    else:
        required_capabilities = []
        errors.append("request.required_capabilities must be a list/tuple of non-empty strings.")

    raw_task = request.get("task")
    task: str | None
    if raw_task is None or raw_task == "":
        task = None
    elif isinstance(raw_task, str) and raw_task.strip():
        task = raw_task.strip()
    else:
        task = None
        errors.append("request.task must be a non-empty string when provided.")

    complexity_map = opts["complexity_requirements"]
    allowed_complexities = list(complexity_map.keys())
    raw_complexity = request.get("complexity")
    complexity: str | None = None
    complexity_tier: dict[str, Any] | None = None
    if raw_complexity is not None and raw_complexity != "":
        if not isinstance(raw_complexity, str) or raw_complexity.strip() not in complexity_map:
            errors.append(
                f"request.complexity must be one of: {', '.join(allowed_complexities)}."
            )
        else:
            complexity = raw_complexity.strip()
            complexity_tier = complexity_map[complexity]

    if errors:
        return errors, None

    tier_min_quality: float | None = None
    tier_capabilities: list[str] = []
    if complexity_tier is not None:
        candidate_min = complexity_tier.get("min_quality")
        if candidate_min is not None:
            tier_min_quality = float(candidate_min)
        raw_tier_caps = complexity_tier.get("required_capabilities")
        if raw_tier_caps is not None:
            tier_capabilities = list(raw_tier_caps)

    if min_quality is not None and tier_min_quality is not None:
        effective_min_quality: float | None = max(float(min_quality), tier_min_quality)
    elif min_quality is not None:
        effective_min_quality = float(min_quality)
    else:
        effective_min_quality = tier_min_quality

    buffered_output_tokens = compute_buffered_output_tokens(output_tokens, output_growth_factor)
    uncached_input_tokens = float(_to_decimal(input_tokens) - _to_decimal(cached_input_tokens))

    return [], {
        "task": task,
        "complexity": complexity,
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_input_tokens,
        "uncached_input_tokens": (
            int(uncached_input_tokens) if uncached_input_tokens.is_integer() else uncached_input_tokens
        ),
        "output_tokens": output_tokens,
        "output_growth_factor": output_growth_factor,
        "buffered_output_tokens": buffered_output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "headroom_total_tokens": input_tokens + buffered_output_tokens,
        "max_cost": max_cost,
        "max_latency_ms": max_latency_ms,
        "allowed_model_ids": allowed_model_ids,
        "requested_min_quality": min_quality,
        "complexity_min_quality": tier_min_quality,
        "min_quality": effective_min_quality,
        "uncertainty_multiplier": uncertainty_multiplier,
        "requested_capabilities": _dedupe_strings(required_capabilities),
        "complexity_capabilities": _dedupe_strings(tier_capabilities),
        "required_capabilities": _dedupe_strings(required_capabilities + tier_capabilities),
    }


def _validate_model_spec(model: Any) -> list[str]:
    if not isinstance(model, dict):
        return ["model entry must be a dict"]

    issues: list[str] = []
    model_id = model.get("id")
    if not isinstance(model_id, str) or not model_id.strip():
        issues.append("id must be a non-empty string")

    input_price = model.get("input_price_per_1m")
    if not _is_finite_number(input_price) or input_price < 0:
        issues.append("input_price_per_1m must be a finite number >= 0")

    output_price = model.get("output_price_per_1m")
    if not _is_finite_number(output_price) or output_price < 0:
        issues.append("output_price_per_1m must be a finite number >= 0")

    cached_input_price = model.get("cached_input_price_per_1m")
    if cached_input_price is not None and (
        not _is_finite_number(cached_input_price) or cached_input_price < 0
    ):
        issues.append("cached_input_price_per_1m must be a finite number >= 0 when provided")

    estimated_latency_ms = model.get("estimated_latency_ms")
    if estimated_latency_ms is not None and (
        not _is_finite_number(estimated_latency_ms) or estimated_latency_ms < 0
    ):
        issues.append("estimated_latency_ms must be a finite number >= 0 when provided")

    context_limit = model.get("context_limit")
    if not _is_finite_number(context_limit) or context_limit <= 0:
        issues.append("context_limit must be a finite number > 0")

    max_output_tokens = model.get("max_output_tokens")
    if max_output_tokens is not None and (
        not _is_finite_number(max_output_tokens) or max_output_tokens <= 0
    ):
        issues.append("max_output_tokens must be a finite number > 0 when provided")

    capabilities = model.get("capabilities")
    if capabilities is not None and (
        not isinstance(capabilities, (list, tuple))
        or not all(isinstance(c, str) for c in capabilities)
    ):
        issues.append("capabilities must be a list/tuple of strings when provided")

    supported_complexities = model.get("supported_complexities")
    if supported_complexities is not None and (
        not isinstance(supported_complexities, (list, tuple))
        or not all(isinstance(c, str) for c in supported_complexities)
    ):
        issues.append("supported_complexities must be a list/tuple of strings when provided")

    enabled = model.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        issues.append("enabled must be a bool when provided")

    return issues


def _evaluate_model(
    model: Any,
    req: dict[str, Any],
    opts: dict[str, Any],
) -> tuple[dict[str, Any], tuple[Any, ...] | None]:
    exclusions: list[dict[str, str]] = []
    spec_issues = _validate_model_spec(model)
    model_id = (
        model["id"]
        if isinstance(model, dict) and isinstance(model.get("id"), str) and model["id"].strip()
        else "(invalid)"
    )

    if spec_issues:
        exclusions.append(
            {
                "code": "invalid_model_spec",
                "label": "Invalid model specification",
                "detail": f"Invalid catalog fields: {'; '.join(spec_issues)}.",
            }
        )
        return (
            {
                "model": model,
                "model_id": model_id,
                "estimated_cost": None,
                "headroom_cost": None,
                "cached_pricing_applied": False,
                "estimated_latency_ms": None,
                "quality_score": None,
                "quality_margin": None,
                "effective_quality": None,
                "qualified": False,
                "rank": None,
                "exclusions": exclusions,
            },
            None,
        )

    if model.get("enabled") is False:
        exclusions.append(
            {
                "code": "model_disabled",
                "label": "Model disabled",
                "detail": "Model is marked enabled=False in the catalog.",
            }
        )

    allowed_model_ids = req["allowed_model_ids"]
    if allowed_model_ids is not None and model_id.strip() not in set(allowed_model_ids):
        exclusions.append(
            {
                "code": "not_in_allowlist",
                "label": "Model not in allowlist",
                "detail": (
                    f'Model "{model_id}" is not in caller-supplied '
                    f"allowed_model_ids [{', '.join(allowed_model_ids)}]."
                ),
            }
        )

    estimated_latency_ms = model.get("estimated_latency_ms")
    max_latency_ms = req["max_latency_ms"]
    if max_latency_ms is not None:
        if estimated_latency_ms is None:
            exclusions.append(
                {
                    "code": "missing_latency_estimate",
                    "label": "Missing latency estimate",
                    "detail": (
                        f"max_latency_ms {max_latency_ms} ms requested, "
                        "but model omits estimated_latency_ms."
                    ),
                }
            )
        elif _to_decimal(estimated_latency_ms) > _to_decimal(max_latency_ms):
            exclusions.append(
                {
                    "code": "latency_limit_exceeded",
                    "label": "Latency limit exceeded",
                    "detail": (
                        f"Estimated latency {estimated_latency_ms} ms exceeds "
                        f"max_latency_ms {max_latency_ms} ms."
                    ),
                }
            )

    supported_complexities = model.get("supported_complexities")
    if (
        req["complexity"] is not None
        and supported_complexities is not None
        and req["complexity"] not in supported_complexities
    ):
        exclusions.append(
            {
                "code": "complexity_not_supported",
                "label": "Complexity tier not supported",
                "detail": (
                    f"Model supports complexities [{', '.join(supported_complexities)}], "
                    f"not requested \"{req['complexity']}\"."
                ),
            }
        )

    cap_set = set(model.get("capabilities") or ())
    missing_caps = [cap for cap in req["required_capabilities"] if cap not in cap_set]
    if missing_caps:
        exclusions.append(
            {
                "code": "missing_capability",
                "label": "Missing required capability",
                "detail": f"Missing: {', '.join(missing_caps)}.",
            }
        )

    context_limit = model["context_limit"]
    if req["total_tokens"] > context_limit:
        exclusions.append(
            {
                "code": "context_limit_exceeded",
                "label": "Context limit exceeded",
                "detail": (
                    f"Baseline total {req['total_tokens']:,} tokens exceeds "
                    f"context_limit {context_limit:,}."
                ),
            }
        )
    elif req["headroom_total_tokens"] > context_limit:
        exclusions.append(
            {
                "code": "context_headroom_exceeded",
                "label": "Context headroom exceeded",
                "detail": (
                    f"Headroom total {req['headroom_total_tokens']:,} tokens "
                    f"({req['output_growth_factor']}x output) exceeds context_limit "
                    f"{context_limit:,}; baseline is {req['total_tokens']:,}."
                ),
            }
        )

    max_output_tokens = model.get("max_output_tokens")
    if max_output_tokens is not None:
        if req["output_tokens"] > max_output_tokens:
            exclusions.append(
                {
                    "code": "output_limit_exceeded",
                    "label": "Output limit exceeded",
                    "detail": (
                        f"Baseline output {req['output_tokens']:,} tokens exceeds "
                        f"max_output_tokens {max_output_tokens:,}."
                    ),
                }
            )
        elif req["buffered_output_tokens"] > max_output_tokens:
            exclusions.append(
                {
                    "code": "output_headroom_exceeded",
                    "label": "Output headroom exceeded",
                    "detail": (
                        f"Headroom output {req['buffered_output_tokens']:,} tokens "
                        f"({req['output_growth_factor']}x) exceeds max_output_tokens "
                        f"{max_output_tokens:,}; baseline is {req['output_tokens']:,}."
                    ),
                }
            )

    quality_score: float | None = None
    quality_margin: float | None = None
    effective_quality: float | None = None
    effective_quality_exact: Decimal | None = None
    quality_active = req["min_quality"] is not None or opts["require_quality_evidence"] is True

    quality_map = model.get("quality")
    evidence = (
        quality_map.get(req["task"])
        if req["task"] is not None and isinstance(quality_map, dict)
        else None
    )
    if isinstance(evidence, dict):
        raw_score = evidence.get("score")
        raw_margin = evidence.get("margin")
        if _is_finite_number(raw_score) and 0 <= raw_score <= 1:
            quality_score = float(raw_score)
        if _is_finite_number(raw_margin) and raw_margin >= 0:
            quality_margin = float(raw_margin)
        if quality_score is not None and quality_margin is not None:
            effective_quality_exact = max(
                Decimal(0),
                _to_decimal(raw_score)
                - _to_decimal(req["uncertainty_multiplier"]) * _to_decimal(raw_margin),
            )
            effective_quality = float(effective_quality_exact)

    if quality_active:
        if req["task"] is None:
            exclusions.append(
                {
                    "code": "missing_task_key",
                    "label": "Missing task key",
                    "detail": "Quality check requires request.task to look up task-specific evidence.",
                }
            )
        elif quality_score is None:
            exclusions.append(
                {
                    "code": "missing_quality_evidence",
                    "label": "Missing quality evidence",
                    "detail": f"No valid quality score in [0, 1] supplied for task \"{req['task']}\".",
                }
            )
        elif quality_margin is None:
            exclusions.append(
                {
                    "code": "missing_uncertainty_evidence",
                    "label": "Missing uncertainty margin",
                    "detail": (
                        f"Task \"{req['task']}\" provides score {quality_score:.2f} "
                        "without a valid non-negative uncertainty margin."
                    ),
                }
            )
        elif req["min_quality"] is not None and effective_quality_exact < _to_decimal(req["min_quality"]):
            exclusions.append(
                {
                    "code": "quality_lcb_below_threshold",
                    "label": "Quality LCB below threshold",
                    "detail": (
                        f"LCB {effective_quality:.3f} (score {quality_score:.2f} - "
                        f"{req['uncertainty_multiplier']} x {quality_margin:.2f}) is below "
                        f"effective min_quality {req['min_quality']:.2f}."
                    ),
                }
            )

    cached_input_tokens = req["cached_input_tokens"]
    cached_input_price = model.get("cached_input_price_per_1m")
    cached_pricing_applied = cached_input_tokens > 0 and cached_input_price is not None

    estimated_cost_exact = _exact_cost(
        req["input_tokens"],
        req["output_tokens"],
        model["input_price_per_1m"],
        model["output_price_per_1m"],
        cached_input_tokens=cached_input_tokens,
        cached_input_price_per_1m=cached_input_price,
    )
    headroom_cost_exact = _exact_cost(
        req["input_tokens"],
        req["buffered_output_tokens"],
        model["input_price_per_1m"],
        model["output_price_per_1m"],
        cached_input_tokens=cached_input_tokens,
        cached_input_price_per_1m=cached_input_price,
    )
    estimated_cost = float(estimated_cost_exact)
    headroom_cost = float(headroom_cost_exact)

    max_cost = req["max_cost"]
    if max_cost is not None:
        max_cost_exact = _to_decimal(max_cost)
        if estimated_cost_exact > max_cost_exact:
            exclusions.append(
                {
                    "code": "budget_exceeded",
                    "label": "Budget exceeded",
                    "detail": (
                        f"Baseline cost {format_cost(estimated_cost)} exceeds max_cost "
                        f"{format_cost(max_cost)} (headroom cost {format_cost(headroom_cost)})."
                    ),
                }
            )
        elif headroom_cost_exact > max_cost_exact:
            exclusions.append(
                {
                    "code": "budget_headroom_exceeded",
                    "label": "Budget headroom exceeded",
                    "detail": (
                        f"Headroom cost {format_cost(headroom_cost)} "
                        f"({req['output_growth_factor']}x output) exceeds max_cost "
                        f"{format_cost(max_cost)}; baseline cost is {format_cost(estimated_cost)}."
                    ),
                }
            )

    candidate = {
        "model": model,
        "model_id": model_id,
        "estimated_cost": estimated_cost,
        "headroom_cost": headroom_cost,
        "cached_pricing_applied": cached_pricing_applied,
        "estimated_latency_ms": (
            float(estimated_latency_ms) if estimated_latency_ms is not None else None
        ),
        "quality_score": quality_score,
        "quality_margin": quality_margin,
        "effective_quality": effective_quality,
        "qualified": len(exclusions) == 0,
        "rank": None,
        "exclusions": exclusions,
    }
    rank_key = (
        (
            estimated_cost_exact,
            headroom_cost_exact,
            0 if effective_quality_exact is not None else 1,
            -effective_quality_exact if effective_quality_exact is not None else Decimal(0),
            -context_limit,
            model_id,
        )
        if candidate["qualified"]
        else None
    )
    return candidate, rank_key


def validate_task_routes(routes: Any) -> None:
    """Check the approved map independently of the live catalog or request."""
    if not isinstance(routes, dict) or not routes:
        raise ValueError("task_routes must be a non-empty dict.")
    for task, ids in routes.items():
        if not isinstance(task, str) or not task or task != task.strip():
            raise ValueError("task_routes keys must be non-empty, trimmed task names.")
        if (
            not isinstance(ids, (list, tuple))
            or len(ids) not in (1, 2)
            or not all(isinstance(mid, str) and mid and mid == mid.strip() for mid in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError(
                f"task_routes[{task!r}] must list one or two distinct, trimmed model IDs."
            )


def validate_task_fallbacks(routes: dict, fallbacks: Any) -> None:
    """Check optional reserves against a validated primary map."""
    if not isinstance(fallbacks, dict):
        raise ValueError("task_fallbacks must be a dict.")
    for task, mid in fallbacks.items():
        if task not in routes:
            raise ValueError(f"No primary route for task_fallbacks[{task!r}].")
        if not isinstance(mid, str) or not mid or mid != mid.strip() or mid in routes[task]:
            raise ValueError(f"task_fallbacks[{task!r}] requires a distinct, trimmed model ID.")


def route_request(
    catalog: Any,
    request: Any,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select the cheapest qualifying primary, then check an approved reserve if needed.

    Returns a dictionary containing ``status`` (``"selected"`` or ``"no_match"``),
    ``next_action`` (dispatch, review or check_inputs),
    ``selected`` candidate dict (or ``None``), ``reason``, ``candidates``,
    ``qualified``, ``excluded``, ``request_summary``, ``policy``, and ``input_errors``.
    """
    policy = {"name": POLICY_NAME, "version": POLICY_VERSION}
    opts = dict(DEFAULT_OPTIONS)
    if options is not None:
        if not isinstance(options, dict):
            return _no_match_result(
                "Invalid options: expected a dict.",
                policy,
                ["options must be a dict when provided."],
            )
        opts.update(options)

    if not _is_finite_number(opts["default_output_growth_factor"]) or (
        opts["default_output_growth_factor"] < 1
    ):
        return _no_match_result(
            "Invalid options: default_output_growth_factor must be a finite number >= 1.",
            policy,
            ["options.default_output_growth_factor must be a finite number >= 1."],
        )

    if not _is_finite_number(opts["default_uncertainty_multiplier"]) or (
        opts["default_uncertainty_multiplier"] < 0
    ):
        return _no_match_result(
            "Invalid options: default_uncertainty_multiplier must be a finite number >= 0.",
            policy,
            ["options.default_uncertainty_multiplier must be a finite number >= 0."],
        )

    if not isinstance(opts["require_quality_evidence"], bool):
        return _no_match_result(
            "Invalid options: require_quality_evidence must be a bool.",
            policy,
            ["options.require_quality_evidence must be a bool."],
        )

    complexity_errors = _validate_complexity_requirements(opts["complexity_requirements"])
    if complexity_errors:
        return _no_match_result(
            "Invalid options: complexity_requirements is malformed.",
            policy,
            complexity_errors,
        )

    if not isinstance(catalog, (list, tuple)):
        return _no_match_result(
            "Invalid catalog: expected a list or tuple of model dicts.",
            policy,
            ["catalog must be a list or tuple of model dicts."],
        )

    id_counts: dict[str, int] = {}
    for entry in catalog:
        if isinstance(entry, dict):
            raw_id = entry.get("id")
            if isinstance(raw_id, str) and raw_id.strip():
                key = raw_id.strip()
                id_counts[key] = id_counts.get(key, 0) + 1
    duplicate_ids = sorted(model_id for model_id, count in id_counts.items() if count > 1)
    if duplicate_ids:
        message = f"catalog contains duplicate model id(s): {', '.join(duplicate_ids)}."
        return _no_match_result(
            f"Invalid catalog: {message}",
            policy,
            [message],
        )

    errors, normalized = _validate_request(request, opts)
    if errors or normalized is None:
        return _no_match_result(
            f"Invalid request parameters: {' '.join(errors)}",
            policy,
            errors,
        )

    fallback = None
    if "task_fallbacks" in opts and "task_routes" not in opts:
        message = "task_fallbacks requires task_routes."
        return _no_match_result(message, policy, [message])

    if "task_routes" in opts:
        routes = opts["task_routes"]
        try:
            validate_task_routes(routes)
            fallbacks = opts.get("task_fallbacks", {})
            validate_task_fallbacks(routes, fallbacks)
        except ValueError as exc:
            return _no_match_result(f"Invalid options: {exc}", policy, [str(exc)])

        task = normalized["task"]
        if task not in routes:
            message = f"No approved task_routes entry for task {task!r}."
            return _no_match_result(message, policy, [message])

        fallback_id = fallbacks.get(task)
        primary_ids = routes[task]
        approved = sorted([*primary_ids, fallback_id] if fallback_id else primary_ids)
        catalog = [
            model for model in catalog
            if isinstance(model, dict) and model.get("id") in approved
        ]
        missing = sorted(set(approved) - {model["id"] for model in catalog})
        if missing:
            message = f"Approved model IDs missing for {task!r}: {', '.join(missing)}."
            return _no_match_result(message, policy, [message])

        allowed = normalized["allowed_model_ids"]
        if fallback_id:
            fallback = next(model for model in catalog if model["id"] == fallback_id)
            catalog = [model for model in catalog if model["id"] != fallback_id]
            normalized["fallback_model_id"] = fallback_id
            normalized["fallback_checked"] = False
        normalized["route_mode"] = "fixed" if len(primary_ids) == 1 else "selective"
        normalized["approved_model_ids"] = approved
        normalized["effective_model_ids"] = [
            mid for mid in approved if allowed is None or mid in allowed
        ]
        if normalized["min_quality"] is None:
            # A dispatcher may still supply a tier via its validated classifier.
            result = _no_match_result(
                "task_routes requires min_quality or a complexity tier with a quality floor.",
                policy, [],
            )
            result["request_summary"] = normalized
            return result

    evaluated = [_evaluate_model(model, normalized, opts) for model in catalog]
    # Keep the reserve out of price competition. Reuse the exact same gates.
    if fallback is not None and all(key is None for _, key in evaluated):
        evaluated.append(_evaluate_model(fallback, normalized, opts))
        normalized["fallback_checked"] = True

    qualified_pairs = sorted(
        ((rank_key, candidate) for candidate, rank_key in evaluated if rank_key is not None),
        key=lambda pair: pair[0],
    )
    qualified = [candidate for _, candidate in qualified_pairs]
    for idx, entry in enumerate(qualified, start=1):
        entry["rank"] = idx

    excluded = sorted(
        (candidate for candidate, rank_key in evaluated if rank_key is None),
        key=lambda c: c["model_id"],
    )

    selected = qualified[0] if qualified else None
    if selected is not None and normalized.get("fallback_checked"):
        reason = f"No primary qualified. Selected approved fallback {selected['model_id']}."
    elif selected is not None:
        suffix = "" if len(qualified) == 1 else "s"
        reason = (
            f"Selected {selected['model_id']} as the lowest estimated cost "
            f"({format_cost(selected['estimated_cost'])}) among {len(qualified)} "
            f"qualified model{suffix} ({len(excluded)} excluded)."
        )
    else:
        reason = (
            f"No model satisfies all requirements ({len(excluded)} excluded). "
            "Constraints were not relaxed."
        )

    return {
        "status": "selected" if selected is not None else "no_match",
        "next_action": "dispatch" if selected is not None else "review",
        "selected": selected,
        "reason": reason,
        "candidates": qualified + excluded,
        "qualified": qualified,
        "excluded": excluded,
        "request_summary": normalized,
        "policy": policy,
        "input_errors": [],
    }


def dispatch_step(
    catalog: Any,
    adapters: Mapping[str, Callable[[Any, dict[str, Any]], Any]],
    request: Any,
    *,
    payload: Any = None,
    classifier: Callable[[Any, dict[str, Any]], Any] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select a qualifying model and invoke its caller-supplied adapter callable.

    Task complexity remains explicit and caller-supplied. Only when
    ``request["complexity"]`` is omitted/empty *and* a ``classifier`` callable is
    provided is ``classifier(payload, request)`` invoked to supply it, after
    request/options validation. Its result must be a non-empty configured tier.

    Selection includes any approved reserve. Inspect decision["next_action"]
    on no_match. Queueing a review remains the application's responsibility.
    - ``no_match`` and ``missing_adapter`` return without calling any model.
    - Exceptions from ``classifier`` or the selected adapter propagate directly.
    """
    # Reuse routing validation before any potentially costly classifier callback.
    # A valid no-match decision is not an input error: classification may still run.
    decision = route_request(catalog, request, options=options)
    complexity_source = "none"

    if isinstance(request, dict):
        caller_complexity = request.get("complexity")
        if caller_complexity is not None and caller_complexity != "":
            complexity_source = "caller"
        elif classifier is not None and not decision["input_errors"]:
            complexity_map = (
                options.get("complexity_requirements", DEFAULT_COMPLEXITY_REQUIREMENTS)
                if options is not None else DEFAULT_COMPLEXITY_REQUIREMENTS
            )
            classified = classifier(payload, request)
            complexity_source = "classifier"
            if (
                not isinstance(classified, str)
                or not classified.strip()
                or classified.strip() not in complexity_map
            ):
                message = (
                    "classifier must return a non-empty valid request.complexity tier; "
                    f"expected one of: {', '.join(complexity_map)}."
                )
                decision = _no_match_result(message, decision["policy"], [message])
            else:
                effective_request = {**request, "complexity": classified}
                decision = route_request(catalog, effective_request, options=options)

    if decision["status"] != "selected" or decision["selected"] is None:
        return {
            "status": "no_match",
            "model_id": None,
            "response": None,
            "adapter_called": False,
            "complexity_source": complexity_source,
            "decision": decision,
            "error": decision["reason"],
        }

    model_id = decision["selected"]["model_id"]
    if not isinstance(adapters, Mapping):
        return {
            "status": "missing_adapter",
            "model_id": model_id,
            "response": None,
            "adapter_called": False,
            "complexity_source": complexity_source,
            "decision": decision,
            "error": "adapters must be a mapping of model_id -> callable.",
        }

    adapter = adapters.get(model_id)
    if not callable(adapter):
        return {
            "status": "missing_adapter",
            "model_id": model_id,
            "response": None,
            "adapter_called": False,
            "complexity_source": complexity_source,
            "decision": decision,
            "error": f'No callable adapter registered for selected model "{model_id}".',
        }

    # Intentionally unguarded: adapter errors propagate with no fallback or retry.
    response = adapter(payload, decision)
    return {
        "status": "dispatched",
        "model_id": model_id,
        "response": response,
        "adapter_called": True,
        "complexity_source": complexity_source,
        "decision": decision,
        "error": None,
    }


class AgentStepRouter:
    """Thin reusable wrapper binding a model catalog and provider adapters."""

    def __init__(
        self,
        catalog: Any,
        adapters: Mapping[str, Callable[[Any, dict[str, Any]], Any]],
        *,
        classifier: Callable[[Any, dict[str, Any]], Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> None:
        self.catalog = catalog
        self.adapters = adapters
        self.classifier = classifier
        self.options = options

    def route(self, request: Any) -> dict[str, Any]:
        """Select a qualifying model without invoking any adapter."""
        return route_request(self.catalog, request, options=self.options)

    def run_step(self, request: Any, payload: Any = None) -> dict[str, Any]:
        """Route a single agent step and dispatch it to the selected adapter."""
        return dispatch_step(
            self.catalog,
            self.adapters,
            request,
            payload=payload,
            classifier=self.classifier,
            options=self.options,
        )


def _run_demo() -> None:
    call_counts: dict[str, int] = {}

    def make_mock_adapter(model_id: str, style: str) -> Callable[[Any, dict[str, Any]], dict[str, Any]]:
        def adapter(payload: Any, decision: dict[str, Any]) -> dict[str, Any]:
            call_counts[model_id] = call_counts.get(model_id, 0) + 1
            sel = decision["selected"]
            prompt = payload.get("prompt", "") if isinstance(payload, dict) else str(payload)
            return {
                "model_id": model_id,
                "mock_output": f"[{style}] handled prompt: {prompt}",
                "estimated_cost": sel["estimated_cost"],
            }

        return adapter

    mock_adapters = {
        "edge-tiny": make_mock_adapter("edge-tiny", "mock-small-fast"),
        "fast-balanced": make_mock_adapter("fast-balanced", "mock-balanced"),
        "long-reader": make_mock_adapter("long-reader", "mock-long-context"),
        "mid-engineer": make_mock_adapter("mid-engineer", "mock-reasoning"),
    }

    router = AgentStepRouter(ILLUSTRATIVE_CATALOG, mock_adapters)

    scenarios = [
        (
            "Simple agent step (caller complexity='low')",
            {
                "task": "extraction",
                "complexity": "low",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "required_capabilities": ["json_mode"],
            },
            {"prompt": "Extract order_id and total from this receipt."},
        ),
        (
            "Medium agent step (caller complexity='medium', LCB filters noise)",
            {
                "task": "extraction",
                "complexity": "medium",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "required_capabilities": ["json_mode"],
            },
            {"prompt": "Extract structured line items with tax validation."},
        ),
        (
            "Complex agent step (caller complexity='high', adds reasoning)",
            {
                "task": "extraction",
                "complexity": "high",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "required_capabilities": ["json_mode"],
            },
            {"prompt": "Reconcile conflicting clauses and extract obligations."},
        ),
        (
            "Headroom squeeze (no_match — no adapter called)",
            {
                "task": "extraction",
                "complexity": "medium",
                "input_tokens": 2_000,
                "output_tokens": 600,
                "output_growth_factor": 1.5,
                "max_cost": 0.00125,
                "min_quality": 0.80,
                "required_capabilities": ["json_mode"],
            },
            {"prompt": "Should never reach any mock adapter."},
        ),
        (
            "Latency cap + allowlist + cached input tokens (long-reader beats mid-engineer)",
            {
                "task": "summarization",
                "complexity": "medium",
                "input_tokens": 20_000,
                "cached_input_tokens": 16_000,
                "output_tokens": 500,
                "max_latency_ms": 2_500,
                "allowed_model_ids": ["long-reader", "mid-engineer", "unverified-beta"],
                "required_capabilities": ["json_mode"],
            },
            {"prompt": "Summarize repeated policy context within 2.5s budget."},
        ),
    ]

    print(f"Policy: {POLICY_NAME} v{POLICY_VERSION} (OFFLINE MOCK DEMO — ILLUSTRATIVE DATA)\n")
    for title, req, payload in scenarios:
        outcome = router.run_step(req, payload=payload)
        dec = outcome["decision"]
        print(f"=== {title} ===")
        if outcome["status"] == "dispatched":
            sel = dec["selected"]
            print(
                f"  STATUS: dispatched | model={outcome['model_id']} "
                f"| complexity_source={outcome['complexity_source']} "
                f"| est={format_cost(sel['estimated_cost'])} "
                f"| headroom={format_cost(sel['headroom_cost'])} "
                f"| LCB={sel['effective_quality']:.3f}"
            )
            print(f"  RESPONSE: {outcome['response']['mock_output']}")
        else:
            print(
                f"  STATUS: {outcome['status']} | adapter_called={outcome['adapter_called']} "
                f"| {outcome['error']}"
            )
        for item in dec["excluded"]:
            codes = ", ".join(ex["code"] for ex in item["exclusions"])
            print(f"    excluded {item['model_id']}: {codes}")
        print()

    # Demonstrate missing_adapter (no fallback to another model)
    incomplete_router = AgentStepRouter(
        ILLUSTRATIVE_CATALOG,
        {"edge-tiny": mock_adapters["edge-tiny"]},
    )
    missing_outcome = incomplete_router.run_step(
        {
            "task": "extraction",
            "complexity": "high",
            "input_tokens": 2_000,
            "output_tokens": 400,
            "max_cost": 0.01,
            "required_capabilities": ["json_mode"],
        },
        payload={"prompt": "Must not fall back to edge-tiny."},
    )
    print("=== Missing adapter (selected mid-engineer, no fallback) ===")
    print(
        f"  STATUS: {missing_outcome['status']} | selected={missing_outcome['model_id']} "
        f"| adapter_called={missing_outcome['adapter_called']} | {missing_outcome['error']}"
    )
    print(f"\nMock adapter call counts: {call_counts}")


if __name__ == "__main__":
    _run_demo()
