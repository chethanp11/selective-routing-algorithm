"""Offline behavioural tests for policy, release scope and workload replay."""

from copy import deepcopy
from itertools import combinations, permutations
from unittest import TestCase
from unittest.mock import Mock, patch

import router
from demo import build
from demo.build import CATALOG, FIXED, IDS, request
from routing_plan import evaluation_plan, recommend_route

A, B, C, D = IDS
SELECTIVE = {**FIXED, "coding": [C, D]}
OPTIONS = {"task_routes": SELECTIVE}


class TestTaskRoutes(TestCase):
    def test_fixed_and_selective_modes(self):
        medium = request("medium")
        fixed = router.route_request(CATALOG, medium, {"task_routes": FIXED})
        self.assertEqual(fixed["selected"]["model_id"], D)
        self.assertEqual(fixed["request_summary"]["route_mode"], "fixed")
        with patch("router._evaluate_model", wraps=router._evaluate_model) as evaluate:
            cheap = router.route_request(CATALOG, medium, OPTIONS)
            self.assertEqual(evaluate.call_count, 2)
        self.assertEqual(cheap["selected"]["model_id"], C)
        self.assertEqual(cheap["request_summary"]["route_mode"], "selective")
        hard = router.route_request(CATALOG, request("high"), OPTIONS)
        self.assertEqual(hard["selected"]["model_id"], D)

    def test_allowlist_is_intersected_and_inputs_unchanged(self):
        req = dict(request("medium"), allowed_model_ids=[A, D])
        original = deepcopy((req, CATALOG, OPTIONS))
        out = router.route_request(CATALOG, req, OPTIONS)
        self.assertEqual(out["selected"]["model_id"], D)
        self.assertEqual(out["request_summary"]["effective_model_ids"], [D])
        self.assertEqual(out["request_summary"]["approved_model_ids"], sorted([C, D]))
        self.assertEqual((req, CATALOG, OPTIONS), original)
        for ids in ([], [A]):
            denied = router.route_request(CATALOG, dict(req, allowed_model_ids=ids), OPTIONS)
            self.assertEqual(denied["status"], "no_match")

    def test_no_unapproved_fallback(self):
        surprise = dict(CATALOG[-1], id="free", input_price_per_1m=0, output_price_per_1m=0)
        catalog = CATALOG + [surprise]
        for extra in (
            {"max_cost": 0},
            {"max_latency_ms": 1},
            {"input_tokens": 300000},
            {"required_capabilities": ["unknown"]},
            {"min_quality": 1},
        ):
            out = router.route_request(catalog, {**request("high"), **extra}, OPTIONS)
            self.assertEqual(out["status"], "no_match")
        out = router.route_request(catalog, request("high"), OPTIONS)
        self.assertEqual(out["selected"]["model_id"], D)

    def test_invalid_map_fails_before_classifier_or_dispatch(self):
        callback = Mock()
        req = dict(request("medium"), complexity=None)
        for bad in (
            None,
            {},
            [],
            {"coding": []},
            {"coding": "id"},
            {"coding": [A, A]},
            {"coding": [A, B, C]},
            {" coding": [A]},
            {"coding": [1]},
            {"coding": [A + " "]},
            {"another": [A]},
            {"coding": [D, "retired"]},
        ):
            with self.subTest(routes=bad):
                result = router.dispatch_step(
                    CATALOG, {D: callback}, req, classifier=callback, options={"task_routes": bad}
                )
                self.assertEqual(result["status"], "no_match")
                self.assertTrue(result["decision"]["input_errors"])
        callback.assert_not_called()

    def test_classifier_resolves_missing_floor_and_wrapper_dispatches_once(self):
        req = dict(request("high"), complexity=None)
        adapter = Mock(return_value="ok")
        classify = Mock(return_value="high")
        app = router.AgentStepRouter(CATALOG, {D: adapter}, options=OPTIONS, classifier=classify)
        self.assertEqual(app.route(req)["status"], "no_match")
        result = app.run_step(req)
        self.assertEqual(result["response"], "ok")
        adapter.assert_called_once()
        classify.assert_called_once()
        self.assertIsNone(req["complexity"])

    def test_unverified_or_removed_fixed_model_blocks_only_affected_task(self):
        catalog = deepcopy(CATALOG)
        catalog[-1]["quality"] = {}
        for pool in [catalog, catalog[:-1]]:
            app = router.AgentStepRouter(pool, {}, options={"task_routes": FIXED})
            self.assertEqual(app.route(request("high"))["status"], "no_match")
            good = app.route(dict(request("medium"), task="summarization"))
            self.assertEqual(good["selected"]["model_id"], B)

    def test_duplicate_ids_still_rejected_and_missing_adapter_does_not_fallback(self):
        decision = router.route_request(CATALOG + [CATALOG[0]], request("medium"), OPTIONS)
        self.assertTrue(decision["input_errors"])
        adapter = Mock()
        result = router.dispatch_step(CATALOG, {D: adapter}, request("medium"), options=OPTIONS)
        self.assertEqual(result["status"], "missing_adapter")
        adapter.assert_not_called()


class TestRecommendations(TestCase):
    def setUp(self):
        self.workload = [(request("medium"), 90000), (request("high"), 10000)]

    def test_break_even_prefers_fixed_and_only_positive_savings_activate_pair(self):
        for overhead, expected in [(453.6, [D]), (454, [D]), (453.59, [D, C])]:
            out = recommend_route(CATALOG, self.workload, extra_pair_cost=overhead)
            self.assertEqual(out["model_ids"], expected)
            self.assertEqual(out["fixed_cost"], 720)
            self.assertAlmostEqual(out["pair_net_savings"], 453.6 - overhead)
        only_routine = recommend_route(CATALOG, self.workload[:1], extra_pair_cost=0)
        self.assertEqual(only_routine["model_ids"], [C])

    def test_compare_with_exhaustive_runtime_replay(self):
        # Independent oracle: actually route through every singleton and pair.
        for overhead in (10, 500):
            feasible = []
            for size in (1, 2):
                for ids in combinations(sorted(IDS), size):
                    total = overhead * (size - 1)
                    for req, count in self.workload:
                        result = router.route_request(
                            CATALOG, req, {"task_routes": {"coding": ids}}
                        )
                        if not result["selected"]:
                            break
                        total += result["selected"]["estimated_cost"] * count
                    else:
                        feasible.append((total, size, list(ids)))
            for models in permutations(CATALOG):
                out = recommend_route(models, self.workload, extra_pair_cost=overhead)
                self.assertEqual(out["model_ids"], min(feasible)[2])

    def test_only_a_pair_can_cover_workload(self):
        rows = [(dict(request("medium"), allowed_model_ids=[C]), 2), self.workload[1]]
        out = recommend_route(CATALOG, rows, extra_pair_cost=1000)
        self.assertEqual(out["reason"], "coverage")
        self.assertIsNone(out["fixed_cost"])
        self.assertIsNone(out["pair_net_savings"])

    def test_uncovered_cases_never_dropped(self):
        rows = [(dict(request("low"), allowed_model_ids=[mid]), 1) for mid in [B, C, D]]
        out = recommend_route(CATALOG, rows, extra_pair_cost=0)
        self.assertEqual(out["mode"], "no_match")
        for bad in (
            [],
            [({}, 1)],
            [(request("medium"), True)],
            [(request("high"), 0)],
            [(dict(request("high"), complexity=None), 1)],
            self.workload + [(dict(request("high"), task="reasoning"), 1)],
        ):
            with self.assertRaises(ValueError):
                recommend_route(CATALOG, bad, extra_pair_cost=0)
        for cost in (-1, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                recommend_route(CATALOG, self.workload, extra_pair_cost=cost)

    def test_reports_uncovered_rows_and_rejected_pair(self):
        out = recommend_route(CATALOG, self.workload, extra_pair_cost=600)
        self.assertEqual(out["best_pair"], sorted([C, D]))
        self.assertEqual(out["pair_inference_cost"], 266.4)
        out = recommend_route(CATALOG[:-1], self.workload, extra_pair_cost=600)
        self.assertEqual(out["uncovered_rows"], [1])

    def test_custom_tier_and_cached_input_pricing(self):
        opts = {"complexity_requirements": {"custom": {"min_quality": 0.8}}}
        req = dict(request("custom"), cached_input_tokens=1000, output_tokens=0)
        out = recommend_route(CATALOG, [(req, 1000)], extra_pair_cost=1, options=opts)
        self.assertEqual(out["fixed_cost"], 0.3)
        self.assertEqual(out["model_ids"], [C])


class TestReleasePlan(TestCase):
    def test_initial_signoff(self):
        plan = evaluation_plan(SELECTIVE, cases_per_pair=100)
        self.assertEqual(plan["supported_pairs"], 5)
        self.assertEqual(plan["assignment_upper_bound"], 2)
        self.assertEqual(plan["component_runs"], 500)
        self.assertEqual(plan["routing_replay_tasks"], ["coding"])

    def test_prompt_and_model_overlap_counted_once(self):
        plan = evaluation_plan(
            SELECTIVE,
            previous_routes=SELECTIVE,
            changed_tasks=["coding"],
            changed_models=[C],
            cases_per_pair=100,
        )
        self.assertEqual(plan["component_runs"], 300)
        self.assertEqual(plan["workflow_review_tasks"], ["coding", "reasoning"])

    def test_promotion_removal_and_replacement(self):
        plan = evaluation_plan(SELECTIVE, previous_routes=FIXED, cases_per_pair=50)
        self.assertEqual(plan["retest_pairs"], [("coding", C)])
        plan = evaluation_plan(FIXED, previous_routes=SELECTIVE, cases_per_pair=50)
        self.assertEqual(plan["component_runs"], 0)
        self.assertEqual(plan["retired_pairs"], [("coding", C)])
        self.assertEqual(plan["routing_replay_tasks"], ["coding"])
        plan = evaluation_plan(
            {**SELECTIVE, "coding": [C, "D-v2"]}, previous_routes=SELECTIVE, cases_per_pair=100
        )
        self.assertEqual(plan["retest_pairs"], [("coding", "D-v2")])
        self.assertEqual(plan["retired_pairs"], [("coding", D)])

    def test_ranking_only_and_unknown_changes(self):
        out = evaluation_plan(
            SELECTIVE, previous_routes=SELECTIVE, cases_per_pair=100, ranking_changed=True
        )
        self.assertEqual(out["component_runs"], 0)
        self.assertEqual(out["routing_replay_tasks"], ["coding"])
        for args in (
            {"changed_tasks": ["typo"]},
            {"changed_models": "bad"},
            {"ranking_changed": 1},
            {"previous_routes": {}},
        ):
            with self.assertRaises((ValueError, TypeError)):
                evaluation_plan(SELECTIVE, cases_per_pair=100, **args)

    def test_demo_build(self):
        html = build.render()
        self.assertNotIn("SCENARIO_DATA", html)
        self.assertIn('"net":253.6', html)
        self.assertEqual(build.scenario(10000, 90, 200)["mode"], "fixed")


class TestFallback(TestCase):
    reserve = build.RESERVE
    catalog = CATALOG + [reserve]
    options = {**OPTIONS, "task_fallbacks": {"coding": reserve["id"]}}

    def test_cheaper_reserve_never_competes_with_eligible_primary(self):
        for pool in (self.catalog, self.catalog[::-1]):
            out = router.route_request(pool, request("high"), self.options)
            self.assertFalse(out["request_summary"]["fallback_checked"])
            self.assertEqual(out["selected"]["model_id"], D)
            self.assertEqual(len(out["candidates"]), 2)

    def test_classifier_then_single_fallback_dispatch(self):
        primary, backup = Mock(), Mock(return_value="done")
        classify = Mock(return_value="high")
        app = router.AgentStepRouter(
            self.catalog, {C: primary, D: primary, self.reserve["id"]: backup},
            options=self.options, classifier=classify,
        )
        req = dict(request(None), max_cost=0.00750)
        before = deepcopy((req, self.catalog, self.options))
        result = app.run_step(req, payload="query")
        decision = result["decision"]
        self.assertEqual(result["status"], "dispatched")
        self.assertEqual(result["response"], "done")
        self.assertEqual(result["model_id"], self.reserve["id"])
        self.assertEqual(decision["next_action"], "dispatch")
        self.assertTrue(decision["request_summary"]["fallback_checked"])
        self.assertEqual({m["model_id"] for m in decision["excluded"]}, {C, D})
        classify.assert_called_once()
        primary.assert_not_called()
        backup.assert_called_once_with("query", decision)
        self.assertEqual((req, self.catalog, self.options), before)

    def test_same_checks_and_review_on_exhaustion(self):
        adapter = Mock()
        for limits, code in [
            ({"max_cost": 0.00550}, "budget_headroom_exceeded"),
            ({"allowed_model_ids": [C, D]}, "not_in_allowlist"),
            ({"max_latency_ms": 5000}, "latency_limit_exceeded"),
            ({"min_quality": 0.89}, "quality_lcb_below_threshold"),
            ({"input_tokens": 300000}, "context_limit_exceeded"),
            ({"required_capabilities": ["unknown"]}, "missing_capability"),
        ]:
            with self.subTest(limits=limits):
                req = {**request("high"), "max_cost": 0.00750, **limits}
                out = router.dispatch_step(
                    self.catalog, {m["id"]: adapter for m in self.catalog}, req, options=self.options
                )
                self.assertEqual(out["status"], "no_match")
                self.assertEqual(out["decision"]["next_action"], "review")
                reserve = next(m for m in out["decision"]["excluded"] if m["model_id"] == self.reserve["id"])
                self.assertIn(code, [e["code"] for e in reserve["exclusions"]])
        adapter.assert_not_called()
        self.assertEqual(build.fallback_example(0.006)["selected"]["headroom_cost"], 0.006)
        self.assertEqual(router.route_request(CATALOG, dict(request("high"), max_cost=0), OPTIONS)["next_action"], "review")

    def test_review_does_not_block_the_next_request(self):
        calls = []

        def record(job, decision):
            calls.append((job, decision["selected"]["model_id"]))

        app = router.AgentStepRouter(
            self.catalog, {m["id"]: record for m in self.catalog}, options=self.options
        )
        results = [
            app.run_step(dict(request("high"), max_cost=limit), payload=job)
            for job, limit in enumerate([0.00750, 0.00550, 0.00800])
        ]
        self.assertEqual([r["status"] for r in results], ["dispatched", "no_match", "dispatched"])
        self.assertEqual(results[1]["decision"]["next_action"], "review")
        self.assertFalse(results[1]["adapter_called"])
        self.assertEqual(calls, [(0, self.reserve["id"]), (2, D)])

    def test_invalid_configuration_never_invokes_classifier(self):
        callback = Mock()
        for mapping in (None, [], {"other": A}, {"coding": C}, {"coding": " "},
                        {"coding": [A]}, {"coding": "retired"}):
            out = router.dispatch_step(
                CATALOG, {}, request(None), classifier=callback,
                options={**OPTIONS, "task_fallbacks": mapping},
            )
            self.assertTrue(out["decision"]["input_errors"])
            self.assertEqual(out["decision"]["next_action"], "check_inputs")
        callback.assert_not_called()
        out = router.route_request(CATALOG, request("high"), {"task_fallbacks": {"coding": D}})
        self.assertTrue(out["input_errors"])

    def test_fixed_primary_and_release_scope(self):
        primary = {"coding": [C]}
        fallback = {"coding": D}
        opts = {"task_routes": primary, "task_fallbacks": fallback}
        self.assertEqual(router.route_request(CATALOG, request("high"), opts)["selected"]["model_id"], D)
        swapped = evaluation_plan(
            {"coding": [D]}, task_fallbacks={"coding": C}, cases_per_pair=100,
            previous_routes=primary, previous_fallbacks=fallback,
        )
        self.assertEqual(swapped["component_runs"], 0)
        self.assertEqual(swapped["routing_replay_tasks"], ["coding"])
        plan = evaluation_plan(
            SELECTIVE, previous_routes=SELECTIVE, task_fallbacks=self.options["task_fallbacks"],
            cases_per_pair=100,
        )
        self.assertEqual(plan["component_runs"], 100)
        self.assertEqual(plan["supported_pairs"], 6)
        self.assertEqual(plan["assignment_upper_bound"], 3)
