"""Build a self-contained, offline explorer from actual Python policy results."""

import json
from itertools import product
from pathlib import Path

from router import ILLUSTRATIVE_CATALOG, route_request
from routing_plan import evaluation_plan, recommend_route

HERE = Path(__file__).parent
IDS = ["edge-tiny", "fast-balanced", "mid-engineer", "frontier-max"]
CATALOG = [m for m in ILLUSTRATIVE_CATALOG if m["id"] in IDS]
FIXED = {
    task: [mid] for task, mid in zip(["extraction", "summarization", "reasoning", "coding"], IDS)
}
# Separate from the four-model cost comparison. E trades latency for price.
RESERVE = {
    **CATALOG[-1], "id": "reserve-e", "estimated_latency_ms": 6000,
    "input_price_per_1m": 3, "output_price_per_1m": 12,
    "quality": {"coding": {"score": 0.90, "margin": 0.02}},
}
VOLUMES = [10000, 25000, 50000, 100000, 250000, 500000, 1000000]
SHARES = [10, 25, 50, 75, 90, 95, 99]
OVERHEADS = [0, 50, 100, 200, 500, 1000, 2000]
CHANGES = {
    "Initial sign-off": {},
    "Coding prompt rewritten": {"changed_tasks": ["coding"]},
    "Summary prompt rewritten": {"changed_tasks": ["summarization"]},
    "Model C upgraded": {"changed_models": [IDS[2]]},
    "Model D upgraded": {"changed_models": [IDS[3]]},
    "Ranking rule changed": {"ranking_changed": True},
}


def request(tier):
    return {"task": "coding", "complexity": tier, "input_tokens": 1000, "output_tokens": 200}


def scenario(volume, share, overhead):
    routine = volume * share // 100
    proposal = recommend_route(
        CATALOG,
        [(request("medium"), routine), (request("high"), volume - routine)],
        extra_pair_cost=overhead,
    )
    # The teaching example labels these models explicitly. Detect drift if
    # someone edits the catalog without updating the corresponding labels.
    if proposal.get("best_fixed_model") != IDS[3] or proposal.get("best_pair") != sorted(IDS[2:]):
        raise ValueError("Update the demo labels for the new model comparison.")
    return {
        "mode": proposal["mode"],
        "ids": proposal["model_ids"],
        "fixed": proposal["fixed_cost"],
        "pair": proposal["pair_cost_with_overhead"],
        "net": proposal["pair_net_savings"],
    }


def profile(ids):
    routes = {**FIXED, "coding": ids}
    summary = evaluation_plan(routes, cases_per_pair=100)
    runs = {}
    for name, change in CHANGES.items():
        plan = evaluation_plan(
            routes, cases_per_pair=100, previous_routes=routes if change else None, **change
        )
        runs[name] = {
            "pairs": plan["retest_pairs"],
            "runs": plan["component_runs"],
            "replay": plan["routing_replay_tasks"],
        }
    chosen = []
    for tier in ("medium", "high"):
        decision = route_request(CATALOG, request(tier), {"task_routes": routes})
        chosen.append(decision["selected"]["model_id"])
    return {
        "routes": routes,
        "choices": chosen,
        "events": runs,
        "pairs": summary["supported_pairs"],
        "paths": summary["assignment_upper_bound"],
    }


def fallback_example(budget):
    options = {
        "task_routes": {**FIXED, "coding": IDS[2:]},
        "task_fallbacks": {"coding": RESERVE["id"]},
    }
    return route_request([*CATALOG, RESERVE], dict(request("high"), max_cost=budget), options)


def render():
    data = {
        "models": IDS,
        "fallback": fallback_example(0.00750)["selected"]["model_id"],
        "exhausted": fallback_example(0.00550)["next_action"],
        "controls": [VOLUMES, SHARES, OVERHEADS],
        "profiles": {},
        "scenarios": {},
    }
    for v, s, h in product(VOLUMES, SHARES, OVERHEADS):
        result = scenario(v, s, h)
        data["scenarios"][f"{v}/{s}/{h}"] = result
        if result["mode"] not in data["profiles"]:
            data["profiles"][result["mode"]] = profile(result["ids"])
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    return (HERE / "template.html").read_text(encoding="utf-8").replace("SCENARIO_DATA", raw)


if __name__ == "__main__":
    path = HERE / "preview.html"
    path.write_text(render(), encoding="utf-8")
    print(f"Open {path.resolve().as_uri()}")
