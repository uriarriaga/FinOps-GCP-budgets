"""Unit tests for python/generate_budgets.py (no live GCP access required)."""

from __future__ import annotations

from pathlib import Path
import unittest

import generate_budgets as gb


FIXTURE_PATH = Path(__file__).resolve().parent.parent / "examples" / "sample_billing_export.json"


class TestGenerateBudgets(unittest.TestCase):
    def test_validate_table_id(self) -> None:
        self.assertEqual(
            gb.validate_table_id("my-proj.billing_ds.gcp_billing_export_resource_v1_012345_6789AB_CDEF01"),
            "my-proj.billing_ds.gcp_billing_export_resource_v1_012345_6789AB_CDEF01",
        )
        with self.assertRaises(ValueError):
            gb.validate_table_id("my-proj.ds.table; DROP TABLE x")

    def test_sanitize_resource_name(self) -> None:
        self.assertEqual(gb.sanitize_resource_name("prod-payments-core"), "prod-payments-core")
        self.assertEqual(gb.sanitize_resource_name("dev-sandbox.test"), "dev-sandbox_test")
        self.assertEqual(gb.sanitize_resource_name("123-app"), "p_123-app")

    def test_calculate_budget(self) -> None:
        self.assertEqual(gb.calculate_budget(4500.50, 1), (1501, False))
        self.assertEqual(gb.calculate_budget(0.50, 1), (1, False))
        self.assertEqual(gb.calculate_budget(0.0, 1), (1, True))
        self.assertEqual(gb.calculate_budget(-25.0, 1), (1, True))

    def test_build_budgets_includes_zero_spend_and_sorts(self) -> None:
        records = gb.load_from_json(FIXTURE_PATH)
        budgets = gb.build_budgets(records, min_budget=1)

        self.assertEqual(
            [b.project_id for b in budgets],
            ["analytics-data-lake", "dev-sandbox.test", "idle-free-tier", "prod-payments-core"],
        )
        self.assertEqual(budgets[0].budget_units, 1000)  # ceil(2999.10 / 3)
        self.assertFalse(budgets[0].is_zero_spend)
        self.assertEqual(budgets[1].budget_units, 40)    # ceil(120.00 / 3)
        self.assertFalse(budgets[1].is_zero_spend)
        self.assertEqual(budgets[2].budget_units, 1)     # zero-spend floor
        self.assertTrue(budgets[2].is_zero_spend)
        self.assertEqual(budgets[3].budget_units, 1501)  # ceil(4500.50 / 3)
        self.assertFalse(budgets[3].is_zero_spend)

    def test_render_terraform_thresholds_and_no_notifications(self) -> None:
        records = gb.load_from_json(FIXTURE_PATH)
        budgets = gb.build_budgets(records, min_budget=1)
        hcl = gb.render_terraform(budgets, source_label="fixture.json")

        self.assertNotIn("all_updates_rule", hcl)
        self.assertNotIn("monitoring_notification_channels", hcl)
        self.assertIn('resource "google_billing_budget" "dev-sandbox_test"', hcl)
        self.assertIn('projects               = ["projects/345678901234"]', hcl)
        self.assertIn('calendar_period        = "MONTH"', hcl)
        self.assertIn('units         = "1501"', hcl)

        # Active projects have 4 threshold_rules; zero-spend project has 1.
        self.assertEqual(hcl.count("threshold_rules {"), 3 * 4 + 1)

        idle_block = hcl.split('resource "google_billing_budget" "idle-free-tier"')[1].split("}\n\nresource")[0]
        self.assertEqual(idle_block.count("threshold_rules {"), 1)
        self.assertIn('units         = "1"', idle_block)
        self.assertIn("threshold_percent = 1.0", idle_block)
        self.assertIn('spend_basis       = "CURRENT_SPEND"', idle_block)
        self.assertNotIn("FORECASTED_SPEND", idle_block)

    def test_deduplicates_sanitized_resource_names(self) -> None:
        records = [
            gb.ProjectSpend("app.one", "111", "App One", "USD", 300.0),
            gb.ProjectSpend("app_one", "222", "App One Alt", "USD", 300.0),
        ]
        budgets = gb.build_budgets(records, min_budget=1)
        self.assertEqual([b.resource_name for b in budgets], ["app_one", "app_one_222"])


if __name__ == "__main__":
    unittest.main()
