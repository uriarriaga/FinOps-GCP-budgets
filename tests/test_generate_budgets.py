"""Unit tests for python/generate_budgets.py (no live GCP access required)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "python"))

import generate_budgets as gb

FIXTURE_PATH = ROOT_DIR / "examples" / "sample_billing_export.json"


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

    def test_load_from_json_malformed_and_non_array(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                gb.load_from_json(bad_json)

            obj_json = Path(tmp) / "obj.json"
            obj_json.write_text('{"project_id": "a"}', encoding="utf-8")
            with self.assertRaises(TypeError):
                gb.load_from_json(obj_json)

    def test_load_from_json_skips_missing_project_identifiers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "partial.json"
            path.write_text(
                json.dumps(
                    [
                        {"project_id": "no-number", "total_net_cost": 50},
                        {"project_number": "999", "total_net_cost": 50},
                        {"project_id": "valid-proj", "project_number": "123", "currency": "eur", "total_net_cost": 90},
                    ]
                ),
                encoding="utf-8",
            )
            records = gb.load_from_json(path)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].project_id, "valid-proj")

            budgets = gb.build_budgets(records, min_budget=1)
            hcl = gb.render_terraform(budgets, source_label="partial.json")
            self.assertIn('currency_code = "EUR"', hcl)

    def test_build_budgets_rejects_invalid_min_budget(self) -> None:
        with self.assertRaises(ValueError):
            gb.build_budgets([], min_budget=0)
        with self.assertRaises(ValueError):
            gb.build_budgets([], min_budget=-5)

    def test_render_terraform_empty_list(self) -> None:
        hcl = gb.render_terraform([], source_label="empty.json")
        self.assertIn("# No projects found.", hcl)
        self.assertNotIn("resource ", hcl)

    def test_load_query_missing_placeholder_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sql_file = Path(tmp) / "bad.sql"
            sql_file.write_text("SELECT 1 FROM some_table;", encoding="utf-8")
            with self.assertRaises(ValueError):
                gb.load_query(sql_file, "proj.ds.tbl")


if __name__ == "__main__":
    unittest.main()
