"""Provider-neutral, deterministic LLM routing prototype for agentic steps.

Policy: LCB + Headroom Min-Cost (`lcb-headroom-min-cost`)
1. Caller supplies task complexity per agent step (never inferred from prompts).
2. Qualify models against catalog validity, complexity eligibility, capabilities,
   context/output limits with output-growth headroom, quality evidence with an
   uncertainty margin (lower confidence bound), and budget headroom.
3. Choose the lowest estimated baseline cost deterministically using a fixed
   tie-break chain. Collect every exclusion reason and return ``status="no_match"``
   rather than silently relaxing constraints.

All values in ``ILLUSTRATIVE_CATALOG`` are synthetic examples for demonstration
only — not live provider pricing or verified benchmark scores.
"""

from __future__ import annotations

from decimal import Decimal
import math
from typing import Any

POLICY_NAME = "lcb-headroom-min-cost"
POLICY_VERSION = "1.1.0"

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
        "output_price_per_1m": 0.24,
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
        "output_price_per_1m": 0.75,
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
        "output_price_per_1m": 1.00,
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
        "output_price_per_1m": 3.20,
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
        "output_price_per_1m": 4.80,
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
        "output_price_per_1m": 16.00,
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
) -> Decimal:
    return (
        _to_decimal(input_tokens) * _to_decimal(input_price_per_1m)
        + _to_decimal(output_tokens) * _to_decimal(output_price_per_1m)
    ) / _ONE_MILLION


def estimate_cost(
    input_tokens: int | float,
    output_tokens: int | float,
    input_price_per_1m: int | float,
    output_price_per_1m: int | float,
) -> float:
    """Estimate request cost from token counts and per-1M-token prices."""
    return float(_exact_cost(input_tokens, output_tokens, input_price_per_1m, output_price_per_1m))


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
        "selected": None,
        "reason": reason,
        "candidates": [],
        "qualified": [],
        "excluded": [],
        "request_summary": None,
        "policy": policy,
        "input_errors": input_errors,
    }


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
        if _is_finite_number(candidate_min):
            tier_min_quality = float(candidate_min)
        raw_tier_caps = complexity_tier.get("required_capabilities")
        if isinstance(raw_tier_caps, (list, tuple)):
            tier_capabilities = [c for c in raw_tier_caps if isinstance(c, str) and c.strip()]

    if min_quality is not None and tier_min_quality is not None:
        effective_min_quality: float | None = max(float(min_quality), tier_min_quality)
    elif min_quality is not None:
        effective_min_quality = float(min_quality)
    else:
        effective_min_quality = tier_min_quality

    buffered_output_tokens = compute_buffered_output_tokens(output_tokens, output_growth_factor)

    return [], {
        "task": task,
        "complexity": complexity,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "output_growth_factor": output_growth_factor,
        "buffered_output_tokens": buffered_output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "headroom_total_tokens": input_tokens + buffered_output_tokens,
        "max_cost": max_cost,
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

    estimated_cost_exact = _exact_cost(
        req["input_tokens"],
        req["output_tokens"],
        model["input_price_per_1m"],
        model["output_price_per_1m"],
    )
    headroom_cost_exact = _exact_cost(
        req["input_tokens"],
        req["buffered_output_tokens"],
        model["input_price_per_1m"],
        model["output_price_per_1m"],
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


def route_request(
    catalog: Any,
    request: Any,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select the lowest-cost qualifying model for a single agent step.

    Returns a dictionary containing ``status`` (``"selected"`` or ``"no_match"``),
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

    if not isinstance(opts["complexity_requirements"], dict) or not opts["complexity_requirements"]:
        return _no_match_result(
            "Invalid options: complexity_requirements must be a non-empty dict.",
            policy,
            ["options.complexity_requirements must be a non-empty dict."],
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

    evaluated = [_evaluate_model(model, normalized, opts) for model in catalog]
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
    if selected is not None:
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
        "selected": selected,
        "reason": reason,
        "candidates": qualified + excluded,
        "qualified": qualified,
        "excluded": excluded,
        "request_summary": normalized,
        "policy": policy,
        "input_errors": [],
    }


def _run_demo() -> None:
    scenarios = [
        (
            "Simple agent step (complexity='low')",
            {
                "task": "extraction",
                "complexity": "low",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "required_capabilities": ["json_mode"],
            },
        ),
        (
            "Medium agent step (complexity='medium', LCB filters noise)",
            {
                "task": "extraction",
                "complexity": "medium",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "required_capabilities": ["json_mode"],
            },
        ),
        (
            "Complex agent step (complexity='high', adds reasoning)",
            {
                "task": "extraction",
                "complexity": "high",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "required_capabilities": ["json_mode"],
            },
        ),
        (
            "Medium step with k=0 (raw score, ignores uncertainty)",
            {
                "task": "extraction",
                "complexity": "medium",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "uncertainty_multiplier": 0,
                "required_capabilities": ["json_mode"],
            },
        ),
        (
            "Headroom squeeze (baseline passes, growth exceeds budget)",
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
        ),
    ]

    print(f"Policy: {POLICY_NAME} v{POLICY_VERSION} (ILLUSTRATIVE DATA ONLY)\n")
    for title, req in scenarios:
        res = route_request(ILLUSTRATIVE_CATALOG, req)
        print(f"=== {title} ===")
        if res["status"] == "selected":
            sel = res["selected"]
            print(
                f"  SELECTED: {sel['model_id']} | est={format_cost(sel['estimated_cost'])} "
                f"| headroom={format_cost(sel['headroom_cost'])} "
                f"| LCB={sel['effective_quality']:.3f} | qualified={len(res['qualified'])}/{len(res['candidates'])}"
            )
        else:
            print(f"  NO MATCH: {res['reason']}")
        for item in res["excluded"]:
            codes = ", ".join(ex["code"] for ex in item["exclusions"])
            print(f"    excluded {item['model_id']}: {codes}")
        print()


if __name__ == "__main__":
    _run_demo()
