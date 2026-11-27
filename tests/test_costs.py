"""Hand-checked billing arithmetic. No credentials, network or real provider calls."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.costs import CostError, cost_summary, load_pricing, money, official_catalog, save_pricing, validate_pricing, safe_cost_summary


def event(provider, usage=None, **extra):
    models = {"openai": "gpt-6.2-astra", "anthropic": "claude-fable-5-2", "jev": "jev-1.14.0"}
    actors = {"openai": "Astra", "anthropic": "Fable", "jev": "Jev"}
    response = {"model": models[provider], "usage": usage or {}, "scripted": False}
    return {"id": "event-1", "actor": actors[provider], "stage": "specialist", "status": "completed",
            "input": {"model": models[provider]}, "output": {"provider": response}, **extra}


class CostTests(unittest.TestCase):
    def summary(self, *events, catalog=None, **run):
        return cost_summary({"mode": "live", "events": list(events), **run}, catalog or official_catalog())

    def test_openai_cache_is_a_subset_and_ttl_is_separate(self):
        usage = {"input_tokens": 1000, "output_tokens": 100,
                 "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 300,
                     "cache_write_tokens_details": {"ttl_30m_tokens": 100, "ttl_12h_tokens": 200}},
                 "output_tokens_details": {"reasoning_tokens": 60}}
        result = self.summary(event("openai", usage))
        # 500*8 + 200*.4 + 100*10 + 200*20 + 100*40, divided by a million.
        self.assertEqual(result["estimated_cost_usd"], "0.01308")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(sum(c["tokens"] for c in result["items"][0]["components"] if c["name"] != "output"), 1000)

    def test_anthropic_cache_counts_are_additional_to_base_input(self):
        usage = {"input_tokens": 500, "output_tokens": 100, "cache_read_input_tokens": 200,
                 "cache_creation_input_tokens": 300, "cache_creation": {
                     "ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 200}}
        result = self.summary(event("anthropic", usage))
        self.assertEqual(result["estimated_cost_usd"], "0.01224")

    def test_jev_free_output_is_explicit_and_tiny_input_never_rounds_to_zero(self):
        result = self.summary(event("jev", {"input_tokens": 1, "output_tokens": 100}))
        self.assertEqual(result["estimated_cost_usd"], "0.000000042")
        self.assertEqual(money(Decimal("0.000000042")), "0.000000042")
        self.assertEqual(result["items"][0]["components"][1]["rate_per_million"], "0")

    def test_failed_response_with_usage_costs_but_missing_response_is_unknown(self):
        billed = event("jev", {"input_tokens": 1000, "output_tokens": 10}, status="failed")
        unknown = event("openai", status="failed")
        result = self.summary(billed, unknown)
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["estimated_cost_usd"])
        self.assertEqual(result["known_subtotal_usd"], "0.000042")
        self.assertTrue(any("usage" in reason for reason in result["missing_reasons"]))

    def test_unmatched_model_no_rates_and_missing_live_receipts_are_not_zero(self):
        e = event("jev", {"input_tokens": 100, "output_tokens": 0})
        e["output"]["provider"]["model"] = "jev-future"
        self.assertEqual(self.summary(e)["status"], "unavailable")
        self.assertIsNone(self.summary(e)["estimated_cost_usd"])
        self.assertEqual(cost_summary({"mode": "live", "events": []}, {"version": 1, "rates": []})["status"], "unavailable")

    def test_no_call_demonstration_and_replayed_events_are_zero(self):
        for run in ({"mode": "demo", "events": []}, {"provider_calls": 0},
                    {"mode": "live", "events": [event("jev", {"input_tokens": 9, "output_tokens": 1}, replayed=True)]}):
            result = cost_summary(run, official_catalog())
            self.assertEqual(result["estimated_cost_usd"], "0")
            self.assertEqual(result["status"], "complete")

    def test_special_tier_region_tools_and_ambiguous_cache_are_unknown(self):
        for key, value in (("speed", "fast"), ("inference_geo", "us"), ("service_tier", "priority"), ("server_tool_use", {"web_search_requests": 1})):
            e = event("anthropic", {"input_tokens": 10, "output_tokens": 20, key: value})
            self.assertEqual(self.summary(e)["status"], "unavailable")
        e = event("openai", {"input_tokens": 20, "output_tokens": 5,
                  "input_tokens_details": {"cached_tokens": 1, "cache_write_tokens": 10}})
        self.assertEqual(self.summary(e)["status"], "unavailable")

    def test_missing_one_rate_yields_known_subtotal_only(self):
        rates = official_catalog()
        del rates["rates"][2]["rates"]["output"]
        result = self.summary(event("jev", {"input_tokens": 1000, "output_tokens": 10}), catalog=rates)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["known_subtotal_usd"], "0.000042")
        self.assertIsNone(result["estimated_cost_usd"])

    def test_no_input_mutation_and_plain_decimal_validation(self):
        run = {"mode": "live", "events": [event("jev", {"input_tokens": 100, "output_tokens": 20})]}
        original = deepcopy(run)
        rates = official_catalog()
        cost_summary(run, rates)
        self.assertEqual(run, original)
        for value in (1.0, "-1", "NaN", "1e2", " 1", "0.0000000000001"):
            bad = deepcopy(rates)
            bad["rates"][0]["rates"]["input"] = value
            with self.assertRaises(CostError):
                validate_pricing(bad)

    def test_persistence_is_atomic_and_official_label_cannot_be_forged(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "pricing.json"
            self.assertEqual(load_pricing(path), {"version": 1, "rates": []})
            rates = official_catalog()
            self.assertEqual(save_pricing(rates, path), load_pricing(path))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertFalse(list(path.parent.glob(".pricing-*")))
            rates["rates"][0]["rates"]["input"] = "0.5"
            with self.assertRaises(CostError):
                save_pricing(rates, path)
            rates["rates"][0]["source_kind"] = "user_provided"
            save_pricing(rates, path)
            self.assertEqual(load_pricing(path)["rates"][0]["rates"]["input"], "0.5")

    def test_safe_projection_is_nonfatal_sanitized_and_immutable(self):
        run = {"mode": "live", "events": [event("jev", {"input_tokens": 3, "output_tokens": 1})]}
        before = deepcopy(run)
        with patch("v3.costs.load_pricing", side_effect=CostError("PRIVATE_MARKER")):
            result = safe_cost_summary(run)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["estimated_cost_usd"])
        self.assertNotIn("PRIVATE_MARKER", str(result))
        self.assertEqual(run, before)

    def test_engine_finishes_even_when_cost_catalog_is_unreadable(self):
        from v3.engine import demo, run
        with patch("v3.costs.load_pricing", side_effect=CostError("bad pricing")):
            result = run(demo()["narrative"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["cost_summary"]["status"], "unavailable")
        self.assertIn("outcomes", result)

    def test_failed_engine_partial_keeps_cost_without_masking_failure(self):
        from v3.engine import demo, run, ScriptedProviders, RunError
        from v3.providers import ProviderError
        provider = ScriptedProviders()
        with patch.object(provider, "complete", side_effect=ProviderError("deliberate offline failure")):
            with self.assertRaises(RunError) as caught:
                run(demo()["narrative"], providers=provider)
        self.assertEqual(caught.exception.partial["status"], "failed")
        self.assertIn("cost_summary", caught.exception.partial)


if __name__ == "__main__":
    unittest.main()
