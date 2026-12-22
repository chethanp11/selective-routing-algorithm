"""Focused unit tests for the provider-neutral Python LLM router."""

from __future__ import annotations

from decimal import Decimal
import copy
import itertools
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

from router import (
    AgentStepRouter,
    ILLUSTRATIVE_CATALOG,
    compute_buffered_output_tokens,
    dispatch_step,
    estimate_cost,
    route_request,
)


def make_catalog() -> list[dict]:
    return [
        {
            "id": "cheap-weak",
            "provider": "p-a",
            "input_price_per_1m": 0.10,
            "output_price_per_1m": 0.30,
            "context_limit": 16_000,
            "max_output_tokens": 2_048,
            "capabilities": ["json_mode"],
            "enabled": True,
            "quality": {
                "extraction": {"score": 0.76, "margin": 0.04},  # LCB = 0.72
                "coding": {"score": 0.55, "margin": 0.05},  # LCB = 0.50
            },
        },
        {
            "id": "noisy-low",
            "provider": "p-b",
            "input_price_per_1m": 0.18,
            "output_price_per_1m": 0.75,
            "context_limit": 32_000,
            "max_output_tokens": 4_096,
            "capabilities": ["json_mode", "tool_calling"],
            "enabled": True,
            "quality": {
                "extraction": {"score": 0.86, "margin": 0.11},  # LCB = 0.75
            },
        },
        {
            "id": "balanced-mid",
            "provider": "p-c",
            "input_price_per_1m": 0.25,
            "output_price_per_1m": 1.00,
            "context_limit": 64_000,
            "max_output_tokens": 8_192,
            "capabilities": ["json_mode", "tool_calling"],
            "enabled": True,
            "quality": {
                "extraction": {"score": 0.88, "margin": 0.04},  # LCB = 0.84
                "coding": {"score": 0.83, "margin": 0.03},  # LCB = 0.80
            },
        },
        {
            "id": "strong-high",
            "provider": "p-d",
            "input_price_per_1m": 2.00,
            "output_price_per_1m": 8.00,
            "context_limit": 200_000,
            "max_output_tokens": 16_384,
            "capabilities": ["json_mode", "tool_calling", "long_context", "vision", "reasoning"],
            "enabled": True,
            "quality": {
                "extraction": {"score": 0.95, "margin": 0.02},  # LCB = 0.93
                "coding": {"score": 0.92, "margin": 0.02},  # LCB = 0.90
            },
        },
    ]


class TestSelection(unittest.TestCase):
    def test_selects_lowest_cost_among_qualified(self) -> None:
        result = route_request(
            make_catalog(),
            {
                "task": "extraction",
                "input_tokens": 2_000,
                "output_tokens": 400,
                "output_growth_factor": 1.25,
                "max_cost": 0.01,
                "min_quality": 0.78,
                "uncertainty_multiplier": 1,
                "required_capabilities": ["json_mode"],
            },
        )
        self.assertEqual(result["status"], "selected")
        self.assertEqual(result["selected"]["model_id"], "balanced-mid")
        self.assertEqual(
            [item["model_id"] for item in result["qualified"]],
            ["balanced-mid", "strong-high"],
        )
        self.assertEqual(
            result["selected"]["estimated_cost"],
            estimate_cost(2_000, 400, 0.25, 1.00),
        )

    def test_excludes_disabled_models(self) -> None:
        catalog = make_catalog()
        catalog.append(
            {
                "id": "disabled-free",
                "input_price_per_1m": 0,
                "output_price_per_1m": 0,
                "context_limit": 200_000,
                "capabilities": ["json_mode"],
                "enabled": False,
                "quality": {"extraction": {"score": 0.99, "margin": 0.01}},
            }
        )
        result = route_request(
            catalog,
            {"task": "extraction", "input_tokens": 1_000, "output_tokens": 200, "min_quality": 0.78},
        )
        self.assertEqual(result["selected"]["model_id"], "balanced-mid")
        disabled = next(item for item in result["excluded"] if item["model_id"] == "disabled-free")
        self.assertIn("model_disabled", [ex["code"] for ex in disabled["exclusions"]])

    def test_does_not_mutate_inputs(self) -> None:
        catalog = make_catalog()
        request = {
            "task": "extraction",
            "complexity": "medium",
            "input_tokens": 1_000,
            "output_tokens": 200,
            "required_capabilities": ["json_mode"],
        }
        catalog_before = copy.deepcopy(catalog)
        request_before = copy.deepcopy(request)
        route_request(catalog, request)
        self.assertEqual(catalog, catalog_before)
        self.assertEqual(request, request_before)


class TestMissingEvidenceAndUncertainty(unittest.TestCase):
    def test_excludes_missing_task_quality_entry(self) -> None:
        result = route_request(
            make_catalog(),
            {"task": "coding", "input_tokens": 1_000, "output_tokens": 300, "min_quality": 0.70},
        )
        noisy = next(item for item in result["excluded"] if item["model_id"] == "noisy-low")
        self.assertIn("missing_quality_evidence", [ex["code"] for ex in noisy["exclusions"]])

    def test_excludes_score_without_uncertainty_margin(self) -> None:
        catalog = [
            {
                "id": "no-margin",
                "input_price_per_1m": 0.05,
                "output_price_per_1m": 0.10,
                "context_limit": 32_000,
                "quality": {"extraction": {"score": 0.99}},
            },
            {
                "id": "with-margin",
                "input_price_per_1m": 0.50,
                "output_price_per_1m": 1.00,
                "context_limit": 32_000,
                "quality": {"extraction": {"score": 0.85, "margin": 0.05}},
            },
        ]
        result = route_request(
            catalog,
            {"task": "extraction", "input_tokens": 1_000, "output_tokens": 200, "min_quality": 0.75},
        )
        self.assertEqual(result["selected"]["model_id"], "with-margin")
        no_margin = next(item for item in result["excluded"] if item["model_id"] == "no-margin")
        self.assertIn("missing_uncertainty_evidence", [ex["code"] for ex in no_margin["exclusions"]])

    def test_uncertainty_margin_filters_high_variance_model(self) -> None:
        with_lcb = route_request(
            make_catalog(),
            {
                "task": "extraction",
                "input_tokens": 1_000,
                "output_tokens": 200,
                "min_quality": 0.78,
                "uncertainty_multiplier": 1,
            },
        )
        self.assertEqual(with_lcb["selected"]["model_id"], "balanced-mid")
        noisy = next(item for item in with_lcb["excluded"] if item["model_id"] == "noisy-low")
        self.assertIn("quality_lcb_below_threshold", [ex["code"] for ex in noisy["exclusions"]])

        raw_only = route_request(
            make_catalog(),
            {
                "task": "extraction",
                "input_tokens": 1_000,
                "output_tokens": 200,
                "min_quality": 0.78,
                "uncertainty_multiplier": 0,
            },
        )
        self.assertEqual(raw_only["selected"]["model_id"], "noisy-low")

    def test_optional_quality_when_no_floor_set(self) -> None:
        catalog = [{"id": "unmeasured", "input_price_per_1m": 0.05, "output_price_per_1m": 0.10, "context_limit": 32_000}]
        allowed = route_request(catalog, {"task": "extraction", "input_tokens": 500, "output_tokens": 100})
        self.assertEqual(allowed["status"], "selected")
        self.assertIsNone(allowed["selected"]["effective_quality"])

        strict = route_request(
            catalog,
            {"task": "extraction", "input_tokens": 500, "output_tokens": 100},
            options={"require_quality_evidence": True},
        )
        self.assertEqual(strict["status"], "no_match")
        self.assertIn("missing_quality_evidence", [ex["code"] for ex in strict["excluded"][0]["exclusions"]])

    def test_missing_task_key_fails_closed_when_quality_required(self) -> None:
        result = route_request(make_catalog(), {"input_tokens": 1_000, "output_tokens": 200, "min_quality": 0.70})
        self.assertEqual(result["status"], "no_match")
        for item in result["excluded"]:
            self.assertIn("missing_task_key", [ex["code"] for ex in item["exclusions"]])


class TestConstraintsAndValidation(unittest.TestCase):
    def test_collects_multiple_exclusions_per_model(self) -> None:
        result = route_request(
            make_catalog(),
            {
                "task": "coding",
                "input_tokens": 15_000,
                "output_tokens": 2_500,
                "output_growth_factor": 1.2,
                "max_cost": 0.002,
                "min_quality": 0.85,
                "required_capabilities": ["tool_calling", "vision"],
            },
        )
        self.assertEqual(result["status"], "no_match")
        self.assertIsNone(result["selected"])
        cheap = next(item for item in result["excluded"] if item["model_id"] == "cheap-weak")
        codes = {ex["code"] for ex in cheap["exclusions"]}
        self.assertTrue(
            {
                "missing_capability",
                "context_limit_exceeded",
                "output_limit_exceeded",
                "quality_lcb_below_threshold",
                "budget_exceeded",
            }.issubset(codes)
        )

    def test_excludes_invalid_specs_including_booleans(self) -> None:
        catalog = [
            {"id": "bool-price", "input_price_per_1m": True, "output_price_per_1m": 1, "context_limit": 10_000},
            {"id": "neg-price", "input_price_per_1m": -1, "output_price_per_1m": 1, "context_limit": 10_000},
            {"id": "valid", "input_price_per_1m": 1, "output_price_per_1m": 1, "context_limit": 10_000},
        ]
        result = route_request(catalog, {"input_tokens": 100, "output_tokens": 100})
        self.assertEqual(result["selected"]["model_id"], "valid")
        self.assertEqual(len(result["excluded"]), 2)
        for item in result["excluded"]:
            self.assertIn("invalid_model_spec", [ex["code"] for ex in item["exclusions"]])

    def test_invalid_request_returns_no_match_with_input_errors(self) -> None:
        result = route_request(
            make_catalog(),
            {"input_tokens": -5, "output_tokens": 100, "output_growth_factor": 0.5, "min_quality": 1.5},
        )
        self.assertEqual(result["status"], "no_match")
        self.assertIsNone(result["selected"])
        self.assertGreaterEqual(len(result["input_errors"]), 3)

    def test_rejects_duplicate_model_ids_deterministically(self) -> None:
        dup_catalog_a = [
            {"id": "dup-model", "input_price_per_1m": 1.0, "output_price_per_1m": 1.0, "context_limit": 32_000},
            {"id": "dup-model", "input_price_per_1m": 1.0, "output_price_per_1m": 1.0, "context_limit": 32_000},
        ]
        dup_catalog_b = [
            {"id": "dup-model", "input_price_per_1m": 1.0, "output_price_per_1m": 1.0, "context_limit": 32_000},
            {"id": " dup-model ", "input_price_per_1m": 0.5, "output_price_per_1m": 0.5, "context_limit": 64_000},
            {"id": "alpha-dup", "input_price_per_1m": 2.0, "output_price_per_1m": 2.0, "context_limit": 16_000},
            {"id": "alpha-dup", "input_price_per_1m": 2.0, "output_price_per_1m": 2.0, "context_limit": 16_000},
        ]
        req = {"input_tokens": 1_000, "output_tokens": 200}

        res_a = route_request(dup_catalog_a, req)
        self.assertEqual(res_a["status"], "no_match")
        self.assertIsNone(res_a["selected"])
        self.assertEqual(res_a["input_errors"], ["catalog contains duplicate model id(s): dup-model."])

        res_b = route_request(dup_catalog_b, req)
        res_b_rev = route_request(list(reversed(dup_catalog_b)), req)
        self.assertEqual(res_b["status"], "no_match")
        self.assertIsNone(res_b["selected"])
        self.assertEqual(
            res_b["input_errors"],
            ["catalog contains duplicate model id(s): alpha-dup, dup-model."],
        )
        self.assertEqual(res_b["input_errors"], res_b_rev["input_errors"])


class TestBudgetAndHeadroom(unittest.TestCase):
    def test_exact_decimal_buffered_output_tokens(self) -> None:
        self.assertEqual(compute_buffered_output_tokens(1_000, 1.1), 1_100)
        self.assertEqual(compute_buffered_output_tokens(1_000, 1.15), 1_150)
        self.assertEqual(compute_buffered_output_tokens(1_001, 1.25), 1_252)

    def test_budget_headroom_exceeded_without_relaxing(self) -> None:
        # balanced-mid: base = (2000*0.25 + 600*1.0)/1e6 = 0.0011 <= 0.00125
        # headroom (1.5x => 900 out) = 0.0014 > 0.00125
        result = route_request(
            ILLUSTRATIVE_CATALOG,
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
        )
        self.assertEqual(result["status"], "no_match")
        balanced = next(item for item in result["excluded"] if item["model_id"] == "fast-balanced")
        codes = [ex["code"] for ex in balanced["exclusions"]]
        self.assertIn("budget_headroom_exceeded", codes)
        self.assertNotIn("budget_exceeded", codes)

    def test_exact_decimal_boundary_budget_is_strict(self) -> None:
        # With exact Decimal math, 0.1 + 0.2 == 0.3 (passes strictly)
        # and 0.3000000000005 > 0.3 (rejected strictly, no epsilon relaxation).
        exact_catalog = [
            {"id": "exact-fit", "input_price_per_1m": 0.1, "output_price_per_1m": 0.2, "context_limit": 2_500_000}
        ]
        exact_res = route_request(
            exact_catalog,
            {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "output_growth_factor": 1, "max_cost": 0.3},
        )
        self.assertEqual(exact_res["status"], "selected")
        self.assertEqual(exact_res["selected"]["model_id"], "exact-fit")

        over_catalog = [
            {
                "id": "tiny-over",
                "input_price_per_1m": 0.1,
                "output_price_per_1m": 0.2000000000005,
                "context_limit": 2_500_000,
            }
        ]
        over_res = route_request(
            over_catalog,
            {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "output_growth_factor": 1, "max_cost": 0.3},
        )
        self.assertEqual(over_res["status"], "no_match")
        self.assertIn("budget_exceeded", [ex["code"] for ex in over_res["excluded"][0]["exclusions"]])

    def test_strict_exact_quality_threshold_boundary(self) -> None:
        # With exact Decimal math, 0.89 - 1 * 0.04 == 0.85 passes strictly,
        # while 0.89 - 1 * 0.0400000000001 == 0.8499999999999 fails strictly.
        catalog = [
            {
                "id": "exact-lcb",
                "input_price_per_1m": 0.5,
                "output_price_per_1m": 0.5,
                "context_limit": 10_000,
                "quality": {"t": {"score": 0.89, "margin": 0.04}},
            },
            {
                "id": "tiny-below",
                "input_price_per_1m": 0.1,
                "output_price_per_1m": 0.1,
                "context_limit": 10_000,
                "quality": {"t": {"score": 0.89, "margin": 0.0400000000001}},
            },
        ]
        res = route_request(
            catalog,
            {"task": "t", "input_tokens": 1_000, "output_tokens": 1_000, "min_quality": 0.85},
        )
        self.assertEqual(res["selected"]["model_id"], "exact-lcb")
        tiny_below = next(item for item in res["excluded"] if item["model_id"] == "tiny-below")
        self.assertIn("quality_lcb_below_threshold", [ex["code"] for ex in tiny_below["exclusions"]])

    def test_context_and_output_headroom_exclusions(self) -> None:
        ctx_res = route_request(
            [{"id": "tight-ctx", "input_price_per_1m": 0.1, "output_price_per_1m": 0.1, "context_limit": 10_000}],
            {"input_tokens": 8_000, "output_tokens": 2_000, "output_growth_factor": 1.25},
        )
        self.assertIn("context_headroom_exceeded", [ex["code"] for ex in ctx_res["excluded"][0]["exclusions"]])

        out_res = route_request(
            [
                {
                    "id": "tight-out",
                    "input_price_per_1m": 0.1,
                    "output_price_per_1m": 0.1,
                    "context_limit": 50_000,
                    "max_output_tokens": 1_000,
                }
            ],
            {"input_tokens": 1_000, "output_tokens": 900, "output_growth_factor": 1.25},
        )
        self.assertIn("output_headroom_exceeded", [ex["code"] for ex in out_res["excluded"][0]["exclusions"]])


class TestTieBreaking(unittest.TestCase):
    def test_tie_break_order_and_determinism(self) -> None:
        # Equal baseline cost -> lower headroom cost wins
        by_headroom = route_request(
            [
                {"id": "high-headroom", "input_price_per_1m": 0.5, "output_price_per_1m": 1.5, "context_limit": 100_000},
                {"id": "low-headroom", "input_price_per_1m": 1.5, "output_price_per_1m": 0.5, "context_limit": 50_000},
            ],
            {"input_tokens": 1_000, "output_tokens": 1_000, "output_growth_factor": 1.5},
        )
        self.assertEqual(by_headroom["selected"]["model_id"], "low-headroom")

        # Equal baseline & headroom cost -> higher LCB wins
        by_quality = route_request(
            [
                {
                    "id": "a-lower-lcb",
                    "input_price_per_1m": 1,
                    "output_price_per_1m": 1,
                    "context_limit": 200_000,
                    "quality": {"t": {"score": 0.85, "margin": 0.05}},
                },
                {
                    "id": "z-higher-lcb",
                    "input_price_per_1m": 1,
                    "output_price_per_1m": 1,
                    "context_limit": 50_000,
                    "quality": {"t": {"score": 0.88, "margin": 0.02}},
                },
            ],
            {"task": "t", "input_tokens": 1_000, "output_tokens": 1_000, "min_quality": 0.7},
        )
        self.assertEqual(by_quality["selected"]["model_id"], "z-higher-lcb")

        # Equal cost & LCB -> larger context_limit wins
        by_context = route_request(
            [
                {
                    "id": "a-small-ctx",
                    "input_price_per_1m": 1,
                    "output_price_per_1m": 1,
                    "context_limit": 32_000,
                    "quality": {"t": {"score": 0.9, "margin": 0.05}},
                },
                {
                    "id": "z-large-ctx",
                    "input_price_per_1m": 1,
                    "output_price_per_1m": 1,
                    "context_limit": 128_000,
                    "quality": {"t": {"score": 0.9, "margin": 0.05}},
                },
            ],
            {"task": "t", "input_tokens": 1_000, "output_tokens": 1_000, "min_quality": 0.7},
        )
        self.assertEqual(by_context["selected"]["model_id"], "z-large-ctx")

        # Full tie -> ascending model id regardless of input order
        fwd = route_request(
            [
                {"id": "model-beta", "input_price_per_1m": 1, "output_price_per_1m": 1, "context_limit": 64_000},
                {"id": "model-alpha", "input_price_per_1m": 1, "output_price_per_1m": 1, "context_limit": 64_000},
            ],
            {"input_tokens": 1_000, "output_tokens": 1_000},
        )
        rev = route_request(
            [
                {"id": "model-alpha", "input_price_per_1m": 1, "output_price_per_1m": 1, "context_limit": 64_000},
                {"id": "model-beta", "input_price_per_1m": 1, "output_price_per_1m": 1, "context_limit": 64_000},
            ],
            {"input_tokens": 1_000, "output_tokens": 1_000},
        )
        self.assertEqual(fwd["selected"]["model_id"], "model-alpha")
        self.assertEqual(rev["selected"]["model_id"], "model-alpha")

    def test_near_equal_costs_are_transitive_and_permutation_invariant(self) -> None:
        # Formerly non-transitive under pairwise absolute tolerance=1e-12:
        # costs differ by 0.8e-12 between adjacent entries and 1.6e-12 end-to-end,
        # while the costlier models have better tie-break attributes (context & id).
        models = [
            {
                "id": "z-cheapest",
                "input_price_per_1m": 1.0,
                "output_price_per_1m": 0.0,
                "context_limit": 1_000_000,
                "quality": {"t": {"score": 0.80, "margin": 0.05}},
            },
            {
                "id": "m-middle",
                "input_price_per_1m": 1.0000000000008,
                "output_price_per_1m": 0.0,
                "context_limit": 1_500_000,
                "quality": {"t": {"score": 0.85, "margin": 0.05}},
            },
            {
                "id": "a-costliest",
                "input_price_per_1m": 1.0000000000016,
                "output_price_per_1m": 0.0,
                "context_limit": 2_000_000,
                "quality": {"t": {"score": 0.90, "margin": 0.05}},
            },
        ]
        # Verify exact Decimal separation is preserved.
        costs = [Decimal(str(m["input_price_per_1m"])) for m in models]
        self.assertTrue(costs[0] < costs[1] < costs[2])

        req = {"task": "t", "input_tokens": 1_000_000, "output_tokens": 0, "min_quality": 0.70}
        expected_order = ["z-cheapest", "m-middle", "a-costliest"]
        for perm in itertools.permutations(models):
            res = route_request(list(perm), req)
            self.assertEqual(res["status"], "selected")
            self.assertEqual(res["selected"]["model_id"], "z-cheapest")
            self.assertEqual([item["model_id"] for item in res["qualified"]], expected_order)

    def test_exact_tie_chain_is_permutation_invariant(self) -> None:
        models = [
            {
                "id": "d-high-headroom",
                "input_price_per_1m": 0.5,
                "output_price_per_1m": 1.5,
                "context_limit": 500_000,
                "quality": {"t": {"score": 0.99, "margin": 0.01}},
            },
            {"id": "c-low-lcb", "input_price_per_1m": 1.5, "output_price_per_1m": 0.5, "context_limit": 500_000, "quality": {"t": {"score": 0.80, "margin": 0.05}}},
            {"id": "b-small-ctx", "input_price_per_1m": 1.5, "output_price_per_1m": 0.5, "context_limit": 50_000, "quality": {"t": {"score": 0.90, "margin": 0.05}}},
            {"id": "a-best", "input_price_per_1m": 1.5, "output_price_per_1m": 0.5, "context_limit": 200_000, "quality": {"t": {"score": 0.90, "margin": 0.05}}},
        ]
        req = {"task": "t", "input_tokens": 1_000, "output_tokens": 1_000, "output_growth_factor": 1.5, "min_quality": 0.70}
        expected = ["a-best", "b-small-ctx", "c-low-lcb", "d-high-headroom"]
        for perm in itertools.permutations(models):
            res = route_request(list(perm), req)
            self.assertEqual([item["model_id"] for item in res["qualified"]], expected)


class TestCallerSuppliedComplexity(unittest.TestCase):
    def test_simple_medium_high_steps_choose_different_models(self) -> None:
        base_req = {
            "task": "extraction",
            "input_tokens": 2_000,
            "output_tokens": 400,
            "output_growth_factor": 1.25,
            "max_cost": 0.01,
            "required_capabilities": ["json_mode"],
        }
        low = route_request(ILLUSTRATIVE_CATALOG, {**base_req, "complexity": "low"})
        medium = route_request(ILLUSTRATIVE_CATALOG, {**base_req, "complexity": "medium"})
        high = route_request(ILLUSTRATIVE_CATALOG, {**base_req, "complexity": "high"})

        self.assertEqual(low["selected"]["model_id"], "edge-tiny")
        self.assertEqual(medium["selected"]["model_id"], "fast-balanced")
        self.assertEqual(high["selected"]["model_id"], "mid-engineer")

        balanced_in_high = next(item for item in high["excluded"] if item["model_id"] == "fast-balanced")
        self.assertIn("missing_capability", [ex["code"] for ex in balanced_in_high["exclusions"]])

    def test_supported_complexities_eligibility(self) -> None:
        catalog = [
            {
                "id": "low-only",
                "input_price_per_1m": 0.05,
                "output_price_per_1m": 0.10,
                "context_limit": 64_000,
                "capabilities": ["reasoning"],
                "supported_complexities": ["low"],
                "quality": {"extraction": {"score": 0.95, "margin": 0.02}},
            },
            {
                "id": "high-ready",
                "input_price_per_1m": 1.00,
                "output_price_per_1m": 2.00,
                "context_limit": 64_000,
                "capabilities": ["reasoning"],
                "supported_complexities": ["medium", "high"],
                "quality": {"extraction": {"score": 0.92, "margin": 0.02}},
            },
        ]
        result = route_request(
            catalog,
            {"task": "extraction", "complexity": "high", "input_tokens": 1_000, "output_tokens": 200},
        )
        self.assertEqual(result["selected"]["model_id"], "high-ready")
        low_only = next(item for item in result["excluded"] if item["model_id"] == "low-only")
        self.assertIn("complexity_not_supported", [ex["code"] for ex in low_only["exclusions"]])

    def test_never_relaxes_caller_or_tier_min_quality(self) -> None:
        catalog = [
            {
                "id": "mid",
                "input_price_per_1m": 0.25,
                "output_price_per_1m": 1.00,
                "context_limit": 64_000,
                "capabilities": ["reasoning"],
                "quality": {"extraction": {"score": 0.90, "margin": 0.04}},  # LCB = 0.86
            }
        ]
        tier_wins = route_request(
            catalog,
            {"task": "extraction", "complexity": "high", "min_quality": 0.60, "input_tokens": 1_000, "output_tokens": 200},
        )
        self.assertEqual(tier_wins["request_summary"]["min_quality"], 0.85)
        self.assertEqual(tier_wins["status"], "selected")

        caller_wins = route_request(
            catalog,
            {"task": "extraction", "complexity": "high", "min_quality": 0.90, "input_tokens": 1_000, "output_tokens": 200},
        )
        self.assertEqual(caller_wins["request_summary"]["min_quality"], 0.90)
        self.assertEqual(caller_wins["status"], "no_match")

    def test_unknown_complexity_fails_closed(self) -> None:
        result = route_request(
            make_catalog(),
            {"task": "extraction", "complexity": "ultra", "input_tokens": 1_000, "output_tokens": 200},
        )
        self.assertEqual(result["status"], "no_match")
        self.assertIsNone(result["selected"])
        self.assertTrue(any("request.complexity" in err for err in result["input_errors"]))


class TestComplexityConfiguration(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = make_catalog()
        self.request = {
            "task": "extraction", "complexity": "medium",
            "input_tokens": 1_000, "output_tokens": 200,
        }

    def test_malformed_maps_fail_closed_without_mutation(self) -> None:
        malformed = [
            None, {}, [], "bad",
            {None: {}}, {1: {}}, {"": {}}, {"   ": {}},
            {"medium": "bad"}, {"medium": None}, {"medium": []},
        ]
        malformed.extend(
            {"medium": {"min_quality": floor}}
            for floor in (float("nan"), float("inf"), -float("inf"), -0.01, 1.01, True, "0.8")
        )
        malformed.extend(
            {"medium": {"required_capabilities": caps}}
            for caps in ("reasoning", {"reasoning"}, ["json_mode", 1],
                         ["json_mode", None], [""], ["  "], ("reasoning", False))
        )
        for requirements in malformed:
            with self.subTest(requirements=requirements):
                options = {"complexity_requirements": requirements}
                before = copy.deepcopy((self.catalog, self.request, options))
                result = route_request(self.catalog, self.request, options)
                self.assertEqual(result["status"], "no_match")
                self.assertIsNone(result["selected"])
                self.assertIsNone(result["request_summary"])
                self.assertEqual(result["candidates"], [])
                self.assertTrue(result["input_errors"])
                self.assertTrue(all("options.complexity_requirements" in error
                                    for error in result["input_errors"]))
                self.assertEqual((self.catalog, self.request, options), before)

    def test_unknown_tier_fields_fail_closed(self) -> None:
        for key in ("min_quailty", "required_capabilties", "extra", 1):
            for tier_name in ("medium", "unused"):
                with self.subTest(key=key, tier_name=tier_name):
                    options = {"complexity_requirements": {"medium": {}, tier_name: {key: 0.95}}}
                    before = copy.deepcopy(options)
                    result = route_request(self.catalog, self.request, options)
                    self.assertEqual(result["status"], "no_match")
                    self.assertTrue(any("unrecognized" in error for error in result["input_errors"]))
                    self.assertTrue(any(repr(key) in error for error in result["input_errors"]))
                    def adapter(payload: object, decision: dict) -> None:
                        self.fail("Unknown tier fields must not dispatch")
                    outcome = dispatch_step(self.catalog, {m["id"]: adapter for m in self.catalog},
                                            self.request, options=options)
                    self.assertFalse(outcome["adapter_called"])
                    self.assertEqual(outcome["status"], "no_match")
                    self.assertEqual(options, before)

    def test_quality_evidence_option_boolean_behavior(self) -> None:
        request = {"task": "missing-task", "input_tokens": 100, "output_tokens": 50}
        for required in (True, False):
            with self.subTest(required=required):
                result = route_request(self.catalog, request, {"require_quality_evidence": required})
                self.assertEqual(result["status"], "no_match" if required else "selected")
                self.assertEqual(result["input_errors"], [])
        default = route_request(self.catalog, request)
        self.assertEqual(default["status"], "selected")

    def test_quality_evidence_option_rejects_non_booleans_without_callbacks(self) -> None:
        def unexpected_callback(*args: object) -> None:
            self.fail("Invalid options must not invoke callbacks")

        request = {"task": "missing-task", "input_tokens": 100, "output_tokens": 50}
        for value in (None, 0, 1, 0.0, "false", "true", [], {}):
            with self.subTest(value=value):
                options = {"require_quality_evidence": value}
                before = copy.deepcopy((request, options))
                result = route_request(self.catalog, request, options)
                self.assertEqual(result["status"], "no_match")
                self.assertTrue(any("require_quality_evidence" in error for error in result["input_errors"]))
                outcome = dispatch_step(
                    self.catalog, {m["id"]: unexpected_callback for m in self.catalog}, request,
                    classifier=unexpected_callback, options=options,
                )
                self.assertEqual(outcome["status"], "no_match")
                self.assertFalse(outcome["adapter_called"])
                self.assertIsNone(outcome["response"])
                self.assertEqual((request, options), before)

    def test_unused_malformed_tiers_are_rejected(self) -> None:
        for invalid in ("bad", {"min_quality": float("nan")},
                        {"required_capabilities": ["reasoning", 42]}):
            for complexity in ("medium", None, "unknown"):
                with self.subTest(invalid=invalid, complexity=complexity):
                    result = route_request(
                        self.catalog, {**self.request, "complexity": complexity},
                        {"complexity_requirements": {"medium": {}, "unused": invalid}},
                    )
                    self.assertEqual(result["status"], "no_match")
                    self.assertTrue(any("unused" in error for error in result["input_errors"]))

    def test_optional_fields_remain_optional(self) -> None:
        for tier in ({}, {"min_quality": None, "required_capabilities": None},
                     {"required_capabilities": []}, {"required_capabilities": ()}):
            with self.subTest(tier=tier):
                result = route_request(self.catalog, self.request,
                                       {"complexity_requirements": {"medium": tier}})
                self.assertEqual(result["status"], "selected")
                self.assertEqual(result["selected"]["model_id"], "cheap-weak")
                self.assertIsNone(result["request_summary"]["min_quality"])
                self.assertEqual(result["request_summary"]["required_capabilities"], [])
                self.assertEqual(result["input_errors"], [])

    def test_quality_boundaries_and_capability_sequences(self) -> None:
        self.catalog[0]["quality"]["extraction"] = {"score": 1.0, "margin": 0.0}
        for floor in (0, 0.0, 1, 1.0):
            for caps in ([" json_mode ", "json_mode"], ("json_mode",)):
                with self.subTest(floor=floor, caps=caps):
                    options = {"complexity_requirements": {
                        "custom": {"min_quality": floor, "required_capabilities": caps},
                    }}
                    request = {**self.request, "complexity": "custom"}
                    before = copy.deepcopy((self.catalog, request, options))
                    result = route_request(self.catalog, request, options)
                    self.assertEqual(result["status"], "selected")
                    self.assertEqual(result["selected"]["model_id"], "cheap-weak")
                    self.assertEqual(result["request_summary"]["min_quality"], floor)
                    self.assertEqual(result["request_summary"]["required_capabilities"], ["json_mode"])
                    self.assertEqual(result["input_errors"], [])
                    self.assertEqual((self.catalog, request, options), before)

    def test_valid_tier_combines_with_request_requirements(self) -> None:
        result = route_request(
            self.catalog, {**self.request, "min_quality": 0.8, "required_capabilities": ["json_mode"]},
            {"complexity_requirements": {"medium": {
                "min_quality": 0.9, "required_capabilities": ("reasoning",),
            }}},
        )
        self.assertEqual(result["selected"]["model_id"], "strong-high")
        self.assertEqual(result["request_summary"]["min_quality"], 0.9)
        self.assertEqual(result["request_summary"]["required_capabilities"], ["json_mode", "reasoning"])

    def test_dispatch_never_calls_adapter_for_invalid_configuration(self) -> None:
        def unexpected_adapter(payload: object, decision: dict) -> None:
            self.fail("Malformed complexity configuration must never call an adapter")

        adapters = {model["id"]: unexpected_adapter for model in self.catalog}
        for invalid in ("bad", {"min_quality": float("nan")},
                        {"required_capabilities": ["json_mode", 1]}):
            for tier_name in ("medium", "unused"):
                with self.subTest(invalid=invalid, tier_name=tier_name):
                    options = {"complexity_requirements": {"medium": {}, tier_name: invalid}}
                    outcome = dispatch_step(self.catalog, adapters, self.request, options=options)
                    self.assertEqual(outcome["status"], "no_match")
                    self.assertFalse(outcome["adapter_called"])
                    self.assertIsNone(outcome["response"])
                    self.assertIsNone(outcome["model_id"])
                    self.assertTrue(outcome["decision"]["input_errors"])


class TestDispatchAndAdapters(unittest.TestCase):
    def _make_mock_adapters(self, calls: list[tuple[str, object, str]]) -> dict:
        def make(model_id: str):
            def adapter(payload, decision):
                calls.append((model_id, payload, decision["selected"]["model_id"]))
                return {"model_id": model_id, "echo": payload}

            return adapter

        return {
            "edge-tiny": make("edge-tiny"),
            "fast-balanced": make("fast-balanced"),
            "mid-engineer": make("mid-engineer"),
        }

    def test_dispatches_low_and_high_complexity_steps_to_mock_adapters(self) -> None:
        calls: list[tuple[str, object, str]] = []
        router = AgentStepRouter(ILLUSTRATIVE_CATALOG, self._make_mock_adapters(calls))
        base = {
            "task": "extraction",
            "input_tokens": 2_000,
            "output_tokens": 400,
            "output_growth_factor": 1.25,
            "max_cost": 0.01,
            "required_capabilities": ["json_mode"],
        }

        low = router.run_step({**base, "complexity": "low"}, payload={"prompt": "simple"})
        high = router.run_step({**base, "complexity": "high"}, payload={"prompt": "complex"})

        self.assertEqual(low["status"], "dispatched")
        self.assertEqual(low["model_id"], "edge-tiny")
        self.assertTrue(low["adapter_called"])
        self.assertEqual(low["complexity_source"], "caller")
        self.assertEqual(low["response"], {"model_id": "edge-tiny", "echo": {"prompt": "simple"}})
        self.assertEqual(low["decision"]["selected"]["model_id"], "edge-tiny")
        self.assertIsNone(low["error"])

        self.assertEqual(high["status"], "dispatched")
        self.assertEqual(high["model_id"], "mid-engineer")
        self.assertTrue(high["adapter_called"])
        self.assertEqual(high["complexity_source"], "caller")
        self.assertEqual(high["response"], {"model_id": "mid-engineer", "echo": {"prompt": "complex"}})
        self.assertEqual(
            calls,
            [
                ("edge-tiny", {"prompt": "simple"}, "edge-tiny"),
                ("mid-engineer", {"prompt": "complex"}, "mid-engineer"),
            ],
        )

    def test_no_match_does_not_call_any_adapter(self) -> None:
        calls: list[tuple[str, object, str]] = []
        outcome = dispatch_step(
            ILLUSTRATIVE_CATALOG,
            self._make_mock_adapters(calls),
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
            payload={"prompt": "blocked"},
        )
        self.assertEqual(outcome["status"], "no_match")
        self.assertIsNone(outcome["model_id"])
        self.assertIsNone(outcome["response"])
        self.assertFalse(outcome["adapter_called"])
        self.assertEqual(outcome["decision"]["status"], "no_match")
        self.assertEqual(calls, [])

    def test_missing_or_non_callable_adapter_does_not_fallback(self) -> None:
        calls: list[tuple[str, object, str]] = []
        adapters = {"edge-tiny": self._make_mock_adapters(calls)["edge-tiny"], "mid-engineer": "not-callable"}
        req = {
            "task": "extraction",
            "complexity": "high",
            "input_tokens": 2_000,
            "output_tokens": 400,
            "max_cost": 0.01,
            "required_capabilities": ["json_mode"],
        }

        non_callable = dispatch_step(ILLUSTRATIVE_CATALOG, adapters, req, payload={"prompt": "x"})
        self.assertEqual(non_callable["status"], "missing_adapter")
        self.assertEqual(non_callable["model_id"], "mid-engineer")
        self.assertFalse(non_callable["adapter_called"])
        self.assertIsNone(non_callable["response"])
        self.assertIn("mid-engineer", non_callable["error"])

        absent = dispatch_step(ILLUSTRATIVE_CATALOG, {}, req, payload={"prompt": "x"})
        self.assertEqual(absent["status"], "missing_adapter")
        self.assertEqual(absent["model_id"], "mid-engineer")
        self.assertFalse(absent["adapter_called"])

        bad_map = dispatch_step(ILLUSTRATIVE_CATALOG, None, req, payload={"prompt": "x"})  # type: ignore[arg-type]
        self.assertEqual(bad_map["status"], "missing_adapter")
        self.assertEqual(bad_map["model_id"], "mid-engineer")
        self.assertFalse(bad_map["adapter_called"])
        self.assertEqual(calls, [])

    def test_adapter_error_propagates_without_retry_or_fallback(self) -> None:
        calls: list[str] = []

        def failing_adapter(payload, decision):
            calls.append("mid-engineer")
            raise RuntimeError("simulated provider failure")

        def backup_adapter(payload, decision):
            calls.append("edge-tiny")
            return "should-not-run"

        with self.assertRaisesRegex(RuntimeError, "simulated provider failure"):
            dispatch_step(
                ILLUSTRATIVE_CATALOG,
                {"mid-engineer": failing_adapter, "edge-tiny": backup_adapter},
                {
                    "task": "extraction",
                    "complexity": "high",
                    "input_tokens": 2_000,
                    "output_tokens": 400,
                    "max_cost": 0.01,
                    "required_capabilities": ["json_mode"],
                },
                payload={"prompt": "boom"},
            )
        self.assertEqual(calls, ["mid-engineer"])

    def test_optional_classifier_used_only_when_complexity_omitted(self) -> None:
        calls: list[tuple[str, object, str]] = []
        classifier_calls: list[object] = []

        def fake_classifier(payload, request):
            classifier_calls.append(payload)
            return "low"

        router = AgentStepRouter(
            ILLUSTRATIVE_CATALOG,
            self._make_mock_adapters(calls),
            classifier=fake_classifier,
        )
        base = {
            "task": "extraction",
            "input_tokens": 2_000,
            "output_tokens": 400,
            "max_cost": 0.01,
            "required_capabilities": ["json_mode"],
        }

        # Caller-supplied complexity wins; classifier is NOT called.
        explicit = router.run_step({**base, "complexity": "high"}, payload={"prompt": "explicit"})
        self.assertEqual(explicit["model_id"], "mid-engineer")
        self.assertEqual(explicit["complexity_source"], "caller")
        self.assertEqual(classifier_calls, [])

        # Omitted complexity delegates to caller-supplied classifier without mutating request.
        req_copy = copy.deepcopy(base)
        classified = router.run_step(req_copy, payload={"prompt": "classify-me"})
        self.assertEqual(classified["model_id"], "edge-tiny")
        self.assertEqual(classified["complexity_source"], "classifier")
        self.assertEqual(classifier_calls, [{"prompt": "classify-me"}])
        self.assertNotIn("complexity", req_copy)

        # Classifier returning invalid tier fails closed without calling any adapter.
        bad_res = dispatch_step(
            ILLUSTRATIVE_CATALOG,
            self._make_mock_adapters(calls),
            base,
            payload={"prompt": "bad"},
            classifier=lambda p, r: "impossible",
        )
        self.assertEqual(bad_res["status"], "no_match")
        self.assertEqual(bad_res["complexity_source"], "classifier")
        self.assertFalse(bad_res["adapter_called"])
        self.assertTrue(any("request.complexity" in err for err in bad_res["decision"]["input_errors"]))

    def test_classifier_error_propagates_and_invalid_request_skips_classifier(self) -> None:
        classifier_called = False

        def exploding_classifier(payload, request):
            nonlocal classifier_called
            classifier_called = True
            raise ValueError("classifier boom")

        # Invalid non-dict request skips classifier and returns no_match cleanly.
        invalid = dispatch_step(
            ILLUSTRATIVE_CATALOG,
            {},
            None,
            classifier=exploding_classifier,
        )
        self.assertEqual(invalid["status"], "no_match")
        self.assertFalse(classifier_called)
        self.assertFalse(invalid["adapter_called"])

        with self.assertRaisesRegex(ValueError, "classifier boom"):
            dispatch_step(
                ILLUSTRATIVE_CATALOG,
                {},
                {"task": "extraction", "input_tokens": 100, "output_tokens": 50},
                classifier=exploding_classifier,
            )


class TestClassifierValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.request = {"task": "extraction", "input_tokens": 100, "output_tokens": 50}
        self.catalog = make_catalog()
        self.adapter_calls: list[str] = []
        self.classifier_calls: list[object] = []

        def adapter(payload: object, decision: dict) -> str:
            self.adapter_calls.append(decision["selected"]["model_id"])
            return "mock response"

        self.adapters = {model["id"]: adapter for model in self.catalog}

    def test_invalid_classifier_outputs_never_dispatch(self) -> None:
        for value in (None, "", "   ", "unknown", "medium", 0, False, [], {}):
            with self.subTest(value=value):
                def classifier(payload: object, request: dict) -> object:
                    self.classifier_calls.append(payload)
                    return value

                before = copy.deepcopy(self.request)
                result = dispatch_step(
                    self.catalog, self.adapters, self.request, classifier=classifier,
                    options={"complexity_requirements": {"custom": {}}},
                )
                self.assertEqual(result["status"], "no_match")
                self.assertFalse(result["adapter_called"])
                self.assertIsNone(result["response"])
                self.assertIsNone(result["model_id"])
                self.assertEqual(result["complexity_source"], "classifier")
                self.assertTrue(result["decision"]["input_errors"])
                self.assertIn("classifier", result["error"])
                self.assertEqual(self.request, before)
        self.assertEqual(len(self.classifier_calls), 9)
        self.assertEqual(self.adapter_calls, [])

    def test_invalid_inputs_skip_classifier(self) -> None:
        def classifier(payload: object, request: dict) -> str:
            self.fail("Invalid inputs must not invoke classifier")

        cases = [
            (None, None), ({}, None),
            ({**self.request, "input_tokens": -1}, None),
            ({**self.request, "output_tokens": float("nan")}, None),
            ({**self.request, "required_capabilities": [1]}, None),
            (self.request, "bad"),
            (self.request, {"default_output_growth_factor": 0}),
            (self.request, {"complexity_requirements": {"unused": "bad"}}),
        ]
        for request, options in cases:
            with self.subTest(request=request, options=options):
                result = dispatch_step(self.catalog, self.adapters, request,
                                       classifier=classifier, options=options)
                self.assertEqual(result["status"], "no_match")
                self.assertTrue(result["decision"]["input_errors"])
                self.assertEqual(result["complexity_source"], "none")
                self.assertFalse(result["adapter_called"])
        self.assertEqual(self.adapter_calls, [])

    def test_omitted_complexity_with_and_without_classifier(self) -> None:
        def classifier(payload: object, request: dict) -> str:
            self.classifier_calls.append(payload)
            return " custom "

        options = {"complexity_requirements": {"custom": {"min_quality": 0.8}}}
        for request in (self.request, {**self.request, "complexity": None},
                        {**self.request, "complexity": ""}):
            with self.subTest(request=request):
                before = copy.deepcopy((request, options))
                plain = dispatch_step(self.catalog, self.adapters, request, options=options)
                self.assertEqual(plain["model_id"], "cheap-weak")
                self.assertEqual(plain["complexity_source"], "none")
                classified = dispatch_step(self.catalog, self.adapters, request,
                                           classifier=classifier, options=options)
                self.assertEqual(classified["model_id"], "balanced-mid")
                self.assertEqual(classified["complexity_source"], "classifier")
                self.assertEqual((request, options), before)
        self.assertEqual(len(self.classifier_calls), 3)

    def test_explicit_complexity_never_invokes_classifier(self) -> None:
        def classifier(payload: object, request: dict) -> str:
            self.fail("Explicit complexity must take precedence")

        for complexity in ("low", "high", "unknown", "   ", 1):
            with self.subTest(complexity=complexity):
                result = dispatch_step(self.catalog, self.adapters,
                                       {**self.request, "complexity": complexity}, classifier=classifier)
                self.assertEqual(result["complexity_source"], "caller")
                self.assertEqual(result["status"], "dispatched" if complexity in ("low", "high") else "no_match")
        self.assertEqual(self.adapter_calls, ["cheap-weak", "strong-high"])

    def test_classifier_exception_propagates_once_without_adapter(self) -> None:
        error = RuntimeError("classifier failure")

        def classifier(payload: object, request: dict) -> str:
            self.classifier_calls.append(payload)
            raise error

        with self.assertRaises(RuntimeError) as raised:
            dispatch_step(self.catalog, self.adapters, self.request, classifier=classifier)
        self.assertIs(raised.exception, error)
        self.assertEqual(self.classifier_calls, [None])
        self.assertEqual(self.adapter_calls, [])


class TestLatencyAllowlistAndCachedPricing(unittest.TestCase):
    def test_latency_optional_for_backwards_compatibility(self) -> None:
        catalog = [
            {
                "id": "no-latency",
                "input_price_per_1m": 0.1,
                "output_price_per_1m": 0.2,
                "context_limit": 32_000,
            },
            {
                "id": "with-latency",
                "input_price_per_1m": 0.5,
                "output_price_per_1m": 1.0,
                "estimated_latency_ms": 200,
                "context_limit": 32_000,
            },
        ]
        # No max_latency_ms -> legacy behavior preserved (no-latency wins on cost).
        unlimited = route_request(catalog, {"input_tokens": 1_000, "output_tokens": 200})
        self.assertEqual(unlimited["selected"]["model_id"], "no-latency")
        self.assertIsNone(unlimited["selected"]["estimated_latency_ms"])

        # With max_latency_ms -> missing latency fails closed.
        limited = route_request(
            catalog,
            {"input_tokens": 1_000, "output_tokens": 200, "max_latency_ms": 200},
        )
        self.assertEqual(limited["selected"]["model_id"], "with-latency")
        self.assertEqual(limited["selected"]["estimated_latency_ms"], 200.0)
        excluded = next(item for item in limited["excluded"] if item["model_id"] == "no-latency")
        self.assertIn("missing_latency_estimate", [ex["code"] for ex in excluded["exclusions"]])

    def test_latency_boundary_and_validation(self) -> None:
        catalog = [
            {
                "id": "exact-boundary",
                "input_price_per_1m": 0.5,
                "output_price_per_1m": 0.5,
                "estimated_latency_ms": 500,
                "context_limit": 16_000,
            },
            {
                "id": "too-slow",
                "input_price_per_1m": 0.1,
                "output_price_per_1m": 0.1,
                "estimated_latency_ms": 500.01,
                "context_limit": 16_000,
            },
            {
                "id": "bad-bool",
                "input_price_per_1m": 0.1,
                "output_price_per_1m": 0.1,
                "estimated_latency_ms": True,
                "context_limit": 16_000,
            },
            {
                "id": "bad-negative",
                "input_price_per_1m": 0.1,
                "output_price_per_1m": 0.1,
                "estimated_latency_ms": -1,
                "context_limit": 16_000,
            },
        ]
        res = route_request(catalog, {"input_tokens": 1_000, "output_tokens": 100, "max_latency_ms": 500})
        self.assertEqual(res["selected"]["model_id"], "exact-boundary")
        by_id = {item["model_id"]: [ex["code"] for ex in item["exclusions"]] for item in res["excluded"]}
        self.assertIn("latency_limit_exceeded", by_id["too-slow"])
        self.assertIn("invalid_model_spec", by_id["bad-bool"])
        self.assertIn("invalid_model_spec", by_id["bad-negative"])

        bad_req = route_request(catalog[:1], {"input_tokens": 100, "output_tokens": 10, "max_latency_ms": -5})
        self.assertEqual(bad_req["status"], "no_match")
        self.assertTrue(any("max_latency_ms" in err for err in bad_req["input_errors"]))

    def test_allowlist_filters_strictly_and_supports_empty_list(self) -> None:
        base_req = {
            "task": "extraction",
            "complexity": "low",
            "input_tokens": 2_000,
            "output_tokens": 400,
            "max_cost": 0.01,
            "required_capabilities": ["json_mode"],
        }
        # None -> no allowlist restriction.
        open_res = route_request(ILLUSTRATIVE_CATALOG, base_req)
        self.assertEqual(open_res["selected"]["model_id"], "edge-tiny")

        # Trimmed allowlist restricts eligible set; quality checks still apply.
        restricted = route_request(
            ILLUSTRATIVE_CATALOG,
            {**base_req, "allowed_model_ids": [" fast-balanced ", "mid-engineer"]},
        )
        self.assertEqual(restricted["selected"]["model_id"], "fast-balanced")
        edge_excl = next(item for item in restricted["excluded"] if item["model_id"] == "edge-tiny")
        self.assertIn("not_in_allowlist", [ex["code"] for ex in edge_excl["exclusions"]])

        # Empty allowlist explicitly permits zero models.
        empty = route_request(ILLUSTRATIVE_CATALOG, {**base_req, "allowed_model_ids": []})
        self.assertEqual(empty["status"], "no_match")
        self.assertTrue(
            all("not_in_allowlist" in [ex["code"] for ex in item["exclusions"]] for item in empty["excluded"])
        )

        # Invalid allowlist fails closed with input_errors.
        invalid = route_request(ILLUSTRATIVE_CATALOG, {**base_req, "allowed_model_ids": ["valid", ""]})
        self.assertEqual(invalid["status"], "no_match")
        self.assertTrue(any("allowed_model_ids" in err for err in invalid["input_errors"]))

    def test_cached_input_pricing_no_double_counting_and_conservative_fallback(self) -> None:
        catalog = [
            {
                "id": "with-cache-price",
                "input_price_per_1m": 1.00,
                "cached_input_price_per_1m": 0.10,
                "output_price_per_1m": 2.00,
                "context_limit": 20_000,
            },
            {
                "id": "no-cache-price",
                "input_price_per_1m": 0.50,
                "output_price_per_1m": 2.00,
                "context_limit": 20_000,
            },
        ]
        # 10,000 total input (8,000 cached + 2,000 uncached) + 1,000 output:
        # with-cache-price: (2000*1.00 + 8000*0.10 + 1000*2.00)/1e6 = 0.0048
        # no-cache-price: conservative full input price = (10000*0.50 + 1000*2.00)/1e6 = 0.0070
        res = route_request(
            catalog,
            {
                "input_tokens": 10_000,
                "cached_input_tokens": 8_000,
                "output_tokens": 1_000,
                "output_growth_factor": 1.0,
            },
        )
        self.assertEqual(res["selected"]["model_id"], "with-cache-price")
        self.assertAlmostEqual(res["selected"]["estimated_cost"], 0.0048)
        self.assertTrue(res["selected"]["cached_pricing_applied"])
        self.assertEqual(res["request_summary"]["uncached_input_tokens"], 2_000)

        fallback = next(item for item in res["qualified"] if item["model_id"] == "no-cache-price")
        self.assertAlmostEqual(fallback["estimated_cost"], 0.0070)
        self.assertFalse(fallback["cached_pricing_applied"])

        # Same request with cached_input_tokens=0 -> no-cache-price wins (0.0070 vs 0.0120).
        no_cache_req = route_request(
            catalog,
            {"input_tokens": 10_000, "output_tokens": 1_000, "output_growth_factor": 1.0},
        )
        self.assertEqual(no_cache_req["selected"]["model_id"], "no-cache-price")
        self.assertFalse(no_cache_req["selected"]["cached_pricing_applied"])

        # Exact Decimal budget boundary with cached input pricing:
        exact_pass = route_request(
            catalog[:1],
            {
                "input_tokens": 10_000,
                "cached_input_tokens": 8_000,
                "output_tokens": 1_000,
                "output_growth_factor": 1.0,
                "max_cost": 0.0048,
            },
        )
        self.assertEqual(exact_pass["status"], "selected")

        tiny_fail = route_request(
            catalog[:1],
            {
                "input_tokens": 10_000,
                "cached_input_tokens": 8_000,
                "output_tokens": 1_000,
                "output_growth_factor": 1.0,
                "max_cost": 0.0047999999999,
            },
        )
        self.assertEqual(tiny_fail["status"], "no_match")

    def test_cached_input_validation_and_context_counting(self) -> None:
        catalog = [
            {
                "id": "ctx-limited",
                "input_price_per_1m": 1.0,
                "cached_input_price_per_1m": 0.1,
                "output_price_per_1m": 1.0,
                "context_limit": 10_000,
            }
        ]
        # Cached tokens > input tokens rejected deterministically.
        too_many = route_request(
            catalog,
            {"input_tokens": 5_000, "cached_input_tokens": 5_001, "output_tokens": 100},
        )
        self.assertEqual(too_many["status"], "no_match")
        self.assertTrue(any("cached_input_tokens" in err for err in too_many["input_errors"]))

        # Cached input tokens still consume the context window.
        ctx_exceeded = route_request(
            catalog,
            {"input_tokens": 9_500, "cached_input_tokens": 8_000, "output_tokens": 1_000},
        )
        self.assertEqual(ctx_exceeded["status"], "no_match")
        self.assertIn("context_limit_exceeded", [ex["code"] for ex in ctx_exceeded["excluded"][0]["exclusions"]])

        # Invalid cached_input_price_per_1m rejected as invalid_model_spec.
        bad_price = route_request(
            [
                {
                    "id": "bad-cache-price",
                    "input_price_per_1m": 1.0,
                    "cached_input_price_per_1m": False,
                    "output_price_per_1m": 1.0,
                    "context_limit": 10_000,
                }
            ],
            {"input_tokens": 1_000, "output_tokens": 100},
        )
        self.assertIn("invalid_model_spec", [ex["code"] for ex in bad_price["excluded"][0]["exclusions"]])

        # Backwards-compatible 4-arg estimate_cost matches keyword cached call.
        self.assertEqual(
            estimate_cost(10_000, 1_000, 1.0, 2.0),
            estimate_cost(10_000, 1_000, 1.0, 2.0, cached_input_tokens=0, cached_input_price_per_1m=0.1),
        )

    def test_permutation_invariance_with_new_fields(self) -> None:
        subset = [
            m for m in ILLUSTRATIVE_CATALOG
            if m["id"] in {"edge-tiny", "fast-balanced", "long-reader", "mid-engineer"}
        ]
        req = {
            "task": "extraction",
            "complexity": "low",
            "input_tokens": 10_000,
            "cached_input_tokens": 6_000,
            "output_tokens": 500,
            "max_latency_ms": 2_500,
            "allowed_model_ids": ["edge-tiny", "fast-balanced", "long-reader", "mid-engineer"],
            "required_capabilities": ["json_mode"],
        }
        baseline = route_request(subset, req)
        expected = [item["model_id"] for item in baseline["qualified"]]
        for perm in itertools.permutations(subset):
            res = route_request(list(perm), req)
            self.assertEqual([item["model_id"] for item in res["qualified"]], expected)
            self.assertEqual(res["selected"]["model_id"], baseline["selected"]["model_id"])


class TestDocumentationHtml(unittest.TestCase):
    def test_integration_guide_openai_responses_adapter_wiring_offline(self) -> None:
        guide = (Path(__file__).parent / "docs" / "INTEGRATION.md").read_text(encoding="utf-8")
        match = re.search(
            r"```python\n(from router import AgentStepRouter\s+def make_openai_adapter[\s\S]*?)```",
            guide,
        )
        self.assertIsNotNone(match, "Expected OpenAI adapter snippet in docs/INTEGRATION.md")

        namespace: dict = {}
        exec(match.group(1), namespace)

        recorded_calls: list[dict] = []

        class FakeResponses:
            def create(self, *, model: str, input: str):
                recorded_calls.append({"model": model, "input": input})
                return SimpleNamespace(output_text=f"fake-response:{model}")

        fake_client = SimpleNamespace(responses=FakeResponses())
        low_outcome, high_outcome = namespace["run_with_client"](fake_client)

        small_id = namespace["SMALL_MODEL_ID"]
        reasoning_id = namespace["REASONING_MODEL_ID"]
        self.assertEqual(low_outcome["status"], "dispatched")
        self.assertEqual(low_outcome["model_id"], small_id)
        self.assertEqual(low_outcome["response"]["output_text"], f"fake-response:{small_id}")
        self.assertEqual(high_outcome["status"], "dispatched")
        self.assertEqual(high_outcome["model_id"], reasoning_id)
        self.assertEqual(high_outcome["response"]["output_text"], f"fake-response:{reasoning_id}")
        self.assertEqual(
            recorded_calls,
            [
                {"model": small_id, "input": "Extract order_id from: Order #1234 shipped."},
                {
                    "model": reasoning_id,
                    "input": "Reconcile conflicting refund clauses and extract obligations.",
                },
            ],
        )

    def test_standalone_html_documents_python_without_js_router(self) -> None:
        html = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
        self.assertIn("https://arxiv.org/abs/2406.18665", html)
        self.assertIn("https://arxiv.org/abs/2605.18796", html)
        self.assertIn("router.py", html)
        self.assertIn("route_request", html)
        self.assertIn("dispatch_step", html)
        self.assertIn("AgentStepRouter", html)
        self.assertIn("Illustrative Example Data", html)
        self.assertIn("caller-supplied", html.lower())
        self.assertNotIn("<script", html.lower())


if __name__ == "__main__":
    unittest.main()
