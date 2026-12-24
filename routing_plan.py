"""Offline recommendations and release planning. No calls to classifiers or models."""

from decimal import Decimal
from itertools import combinations
from math import prod
from typing import Any

from router import (
    _exact_cost, _is_finite_number, route_request, validate_task_fallbacks, validate_task_routes,
)


def recommend_route(
    catalog: list[dict],
    workload: list[tuple[dict, int]],
    *,
    extra_pair_cost: float,
    options: dict | None = None,
) -> dict[str, Any]:
    """Compare fixed models and pairs for one task over a common cost period.

    Each row is (representative request, positive occurrence count). Supply a
    curated catalog and preclassified requests. Compare only fully covered
    solutions. This is a proposal for evaluation, never automatic approval.
    """
    if not _is_finite_number(extra_pair_cost) or extra_pair_cost < 0:
        raise ValueError("extra_pair_cost must be a finite non-negative period cost.")
    if options is not None and (
        not isinstance(options, dict) or "task_routes" in options or "task_fallbacks" in options
    ):
        raise ValueError("Pass a curated catalog and shared options without task_routes or task_fallbacks.")
    if not isinstance(workload, (list, tuple)) or not workload:
        raise ValueError("Supply at least one (request, count) row.")

    task = None
    rows = []
    candidates = set()
    for index, row in enumerate(workload):
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError(f"Expected (request, count) at row {index}.")
        request, count = row
        if type(count) is not int or count <= 0:
            raise ValueError(f"Expected a positive integer count at row {index}.")
        decision = route_request(catalog, request, options)
        if decision["input_errors"]:
            raise ValueError(f"Row {index}: {decision['reason']}")
        summary = decision["request_summary"]
        if not summary["task"] or summary["min_quality"] is None:
            raise ValueError(f"Row {index} requires a task and effective quality floor.")
        if task is not None and task != summary["task"]:
            raise ValueError("Compare one task per workload.")
        task = summary["task"]

        # Qualify once per row, then compare subsets using the same exact costs.
        costs = {}
        for candidate in decision["qualified"]:
            model = candidate["model"]
            mid = candidate["model_id"]
            if mid != mid.strip():
                raise ValueError("Use trimmed catalog IDs for selective routing.")
            costs[mid] = count * _exact_cost(
                summary["input_tokens"],
                summary["output_tokens"],
                model["input_price_per_1m"],
                model["output_price_per_1m"],
                cached_input_tokens=summary["cached_input_tokens"],
                cached_input_price_per_1m=model.get("cached_input_price_per_1m"),
            )
        candidates.update(costs)
        rows.append(costs)

    def best(size):
        # Compare only singletons and pairs, never workflow permutations.
        winner = None
        for ids in combinations(sorted(candidates), size):
            total = Decimal(0)
            for costs in rows:
                cost = min((costs[mid] for mid in ids if mid in costs), default=None)
                if cost is None:
                    break
                total += cost
            else:
                if winner is None or (total, ids) < winner:
                    winner = (total, ids)
        return winner

    fixed = best(1)
    pair = best(2)
    overhead = Decimal(str(extra_pair_cost))
    if fixed is None and pair is None:
        return {
            "task": task,
            "mode": "no_match",
            "model_ids": [],
            "reason": "No single model or pair covers every case.",
            "uncovered_rows": [i for i, costs in enumerate(rows) if not costs],
        }

    if fixed is None:
        chosen, reason = pair, "coverage"
    elif pair and pair[0] + overhead < fixed[0]:
        chosen, reason = pair, "net_savings"
    else:
        chosen, reason = fixed, "prefer_fixed"

    return {
        "task": task,
        "mode": "fixed" if len(chosen[1]) == 1 else "selective",
        "model_ids": list(chosen[1]),
        "reason": reason,
        "best_fixed_model": fixed[1][0] if fixed else None,
        "fixed_cost": float(fixed[0]) if fixed else None,
        "best_pair": list(pair[1]) if pair else None,
        "pair_inference_cost": float(pair[0]) if pair else None,
        "pair_cost_with_overhead": float(pair[0] + overhead) if pair else None,
        "pair_net_savings": float(fixed[0] - pair[0] - overhead) if fixed and pair else None,
    }


def evaluation_plan(
    routes: dict,
    *,
    cases_per_pair: int,
    previous_routes: dict | None = None,
    task_fallbacks: dict | None = None,
    previous_fallbacks: dict | None = None,
    changed_tasks: tuple[str, ...] | list[str] = (),
    changed_models: tuple[str, ...] | list[str] = (),
    ranking_changed: bool = False,
) -> dict[str, Any]:
    """Plan component runs and identify routing/workflow review scope.

    Omit previous_routes for initial qualification. Supply changes to prompts,
    evidence or same-ID model versions explicitly. Counts exclude integration
    and routing tests. A ranking-only change reuses component evidence.
    """
    validate_task_routes(routes)
    if previous_routes is not None:
        validate_task_routes(previous_routes)
    reserves = {} if task_fallbacks is None else task_fallbacks
    old_reserves = {} if previous_fallbacks is None else previous_fallbacks
    validate_task_fallbacks(routes, reserves)
    validate_task_fallbacks(previous_routes or {}, old_reserves)
    if type(cases_per_pair) is not int or cases_per_pair <= 0:
        raise ValueError("cases_per_pair must be a positive integer.")
    if not isinstance(ranking_changed, bool):
        raise TypeError("ranking_changed must be boolean.")

    def pairs(mapping):
        return {(task, mid) for task, ids in mapping.items() for mid in ids}

    current = pairs(routes) | set(reserves.items())
    previous = pairs(previous_routes or {}) | set(old_reserves.items())
    all_pairs = current | previous
    for changes, known in (
        (changed_tasks, {task for task, _ in all_pairs}),
        (changed_models, {mid for _, mid in all_pairs}),
    ):
        if not isinstance(changes, (list, tuple)) or not all(
            isinstance(item, str) and item in known for item in changes
        ):
            raise ValueError("Changes must list task or model names in the current or prior map.")

    retest = current - previous
    retest.update(
        (task, mid) for task, mid in current if task in changed_tasks or mid in changed_models
    )
    removed = previous - current
    impacted = {task for task, _ in retest | removed}
    # Swapping primary and reserve changes routing even if pair coverage is identical.
    impacted.update(task for task, _ in reserves.items() ^ old_reserves.items())
    if ranking_changed:
        impacted.update(task for task, ids in routes.items() if len(ids) == 2)
    return {
        "supported_pairs": len(current),
        "assignment_upper_bound": prod(len(ids) + (task in reserves) for task, ids in routes.items()),
        "retest_pairs": sorted(retest),
        "retired_pairs": sorted(removed),
        "component_runs": len(retest) * cases_per_pair,
        "routing_replay_tasks": sorted(
            task
            for task in impacted
            if task in reserves or task in old_reserves
            or len(routes.get(task, ())) == 2 or len((previous_routes or {}).get(task, ())) == 2
        ),
        "workflow_review_tasks": sorted(impacted),
    }
