#!/usr/bin/env python3
"""Generate Terraform google_billing_budget resources from GCP BigQuery detailed billing export."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Iterable, List, Optional

DEFAULT_QUERY_PATH = Path(__file__).resolve().parent.parent / "queries" / "last_90d_spend.sql"
DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent.parent / "terraform" / "budgets.tf"
CALENDAR_PERIOD = "MONTH"

TABLE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_:-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$")
NON_IDENT_PATTERN = re.compile(r"[^a-z0-9_-]+")


@dataclass(frozen=True)
class ProjectSpend:
    project_id: str
    project_number: str
    project_name: str
    currency: str
    total_net_cost: float


@dataclass(frozen=True)
class BudgetSpec:
    resource_name: str
    project_id: str
    project_number: str
    currency: str
    net_90d_cost: float
    budget_units: int
    is_zero_spend: bool


def validate_table_id(table_id: str) -> str:
    cleaned = table_id.strip().strip("`")
    if not TABLE_ID_PATTERN.match(cleaned):
        raise ValueError(
            f"Invalid BigQuery table ID {table_id!r}. "
            "Expected format: project_id.dataset_id.table_id"
        )
    return cleaned


def load_query(query_path: Path, table_id: str) -> str:
    safe_table = validate_table_id(table_id)
    template = query_path.read_text(encoding="utf-8")
    if "__TABLE_ID__" not in template:
        raise ValueError(f"SQL template {query_path} is missing the __TABLE_ID__ placeholder.")
    return template.replace("__TABLE_ID__", safe_table)


def fetch_from_bigquery(table_id: str, query_path: Path, billing_project: Optional[str]) -> List[ProjectSpend]:
    try:
        from google.cloud import bigquery  # type: ignore import-not-found
    except ImportError as exc:
        raise RuntimeError(
            "google-cloud-bigquery is not installed. Run: pip install -r python/requirements.txt"
        ) from exc

    sql = load_query(query_path, table_id)
    client = bigquery.Client(project=billing_project) if billing_project else bigquery.Client()
    rows = client.query(sql).result()

    results: List[ProjectSpend] = []
    for row in rows:
        results.append(
            ProjectSpend(
                project_id=str(row.project_id),
                project_number=str(row.project_number),
                project_name=str(row.project_name or row.project_id),
                currency=str(row.currency or "USD"),
                total_net_cost=float(row.total_net_cost or 0.0),
            )
        )
    return results


def load_from_json(json_path: Path) -> List[ProjectSpend]:
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array in {json_path}.")

    results: List[ProjectSpend] = []
    for item in raw:
        project_id = item.get("project_id")
        project_number = item.get("project_number")
        if not project_id or not project_number:
            continue
        results.append(
            ProjectSpend(
                project_id=str(project_id),
                project_number=str(project_number),
                project_name=str(item.get("project_name") or project_id),
                currency=str(item.get("currency") or "USD"),
                total_net_cost=float(item.get("total_net_cost") or 0.0),
            )
        )
    return results


def sanitize_resource_name(project_id: str) -> str:
    name = NON_IDENT_PATTERN.sub("_", project_id.lower()).strip("_")
    if not name:
        return "project"
    if name[0].isdigit():
        name = f"p_{name}"
    return name


def calculate_budget(total_net_cost_90d: float, min_budget: int) -> tuple[int, bool]:
    if total_net_cost_90d <= 0:
        return min_budget, True
    monthly_avg = int(math.ceil(total_net_cost_90d / 3.0))
    return max(monthly_avg, min_budget), False


def build_budgets(records: Iterable[ProjectSpend], min_budget: int = 1) -> List[BudgetSpec]:
    if min_budget < 1:
        raise ValueError(f"min_budget must be >= 1, got {min_budget}")

    sorted_records = sorted(records, key=lambda r: (r.project_id, r.project_number))
    used_names: set[str] = set()
    budgets: List[BudgetSpec] = []

    for rec in sorted_records:
        if not rec.project_id or not rec.project_number:
            continue
        units, is_zero = calculate_budget(rec.total_net_cost, min_budget)

        resource_name = sanitize_resource_name(rec.project_id)
        if resource_name in used_names:
            resource_name = f"{resource_name}_{rec.project_number}"
        used_names.add(resource_name)

        budgets.append(
            BudgetSpec(
                resource_name=resource_name,
                project_id=rec.project_id,
                project_number=rec.project_number,
                currency=rec.currency.upper(),
                net_90d_cost=rec.total_net_cost,
                budget_units=units,
                is_zero_spend=is_zero,
            )
        )
    return budgets


def escape_hcl_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render_terraform(budgets: List[BudgetSpec], source_label: str) -> str:
    lines = [
        "# Code generated by FinOps-GCP-budgets (Python CLI). DO NOT EDIT MANUALLY.",
        f"# Source: {source_label}",
        f"# Calendar period: {CALENDAR_PERIOD} (monthly average from last 90 days of net spend)",
        "# Active projects: 50% actual, 90% actual, 100% actual, 100% forecast",
        "# Zero-spend projects: minimum budget with single 100% actual threshold",
        "",
    ]

    if not budgets:
        lines.append("# No projects found.")
        return "\n".join(lines) + "\n"

    for budget in budgets:
        pid = escape_hcl_string(budget.project_id)
        pnum = escape_hcl_string(budget.project_number)
        curr = escape_hcl_string(budget.currency)

        lines.extend(
            [
                f'resource "google_billing_budget" "{budget.resource_name}" {{',
                "  billing_account = var.billing_account_id",
                f'  display_name    = "budget-{pid}"',
                "",
                "  budget_filter {",
                f'    projects               = ["projects/{pnum}"]',
                f'    calendar_period        = "{CALENDAR_PERIOD}"',
                '    credit_types_treatment = "INCLUDE_ALL_CREDITS"',
                "  }",
                "",
                "  amount {",
                "    specified_amount {",
                f'      currency_code = "{curr}"',
                f'      units         = "{budget.budget_units}"',
                "    }",
                "  }",
                "",
            ]
        )

        if budget.is_zero_spend:
            lines.extend(
                [
                    "  threshold_rules {",
                    "    threshold_percent = 1.0",
                    '    spend_basis       = "CURRENT_SPEND"',
                    "  }",
                ]
            )
        else:
            lines.extend(
                [
                    "  threshold_rules {",
                    "    threshold_percent = 0.5",
                    '    spend_basis       = "CURRENT_SPEND"',
                    "  }",
                    "",
                    "  threshold_rules {",
                    "    threshold_percent = 0.9",
                    '    spend_basis       = "CURRENT_SPEND"',
                    "  }",
                    "",
                    "  threshold_rules {",
                    "    threshold_percent = 1.0",
                    '    spend_basis       = "CURRENT_SPEND"',
                    "  }",
                    "",
                    "  threshold_rules {",
                    "    threshold_percent = 1.0",
                    '    spend_basis       = "FORECASTED_SPEND"',
                    "  }",
                ]
            )

        lines.extend(["}", ""])

    return "\n".join(lines)


def print_summary(budgets: List[BudgetSpec]) -> None:
    if not budgets:
        print("No budgets generated.")
        return
    print(f"{'PROJECT ID':<32} {'PROJECT #':<15} {'90D NET':>12} {'BUDGET':>12} {'THRESHOLDS':<12}")
    print("-" * 87)
    for b in budgets:
        thresholds = "1 (100%)" if b.is_zero_spend else "4 (50/90/100/F)"
        print(
            f"{b.project_id:<32} {b.project_number:<15} "
            f"{b.net_90d_cost:>12.2f} {f'{b.budget_units} {b.currency}':>12} {thresholds:<12}"
        )


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate Terraform monthly billing budgets from the last 90 days of GCP detailed billing export data."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument(
        "--table",
        help="Full BigQuery detailed billing export table ID (project.dataset.gcp_billing_export_resource_v1_*).",
    )
    source_group.add_argument(
        "--input-json",
        type=Path,
        help="Path to a JSON array of project spend records (offline mode).",
    )
    parser.add_argument(
        "--query-file",
        type=Path,
        default=DEFAULT_QUERY_PATH,
        help=f"Path to BigQuery SQL template (default: {DEFAULT_QUERY_PATH}).",
    )
    parser.add_argument(
        "--billing-project",
        help="Optional GCP project ID used to run the BigQuery query job.",
    )
    parser.add_argument(
        "--min-budget",
        type=int,
        default=1,
        help="Minimum budget floor in integer currency units (also used for zero-spend projects). Default: 1.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output Terraform file path (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print summary table without writing the output Terraform file.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    if args.input_json is not None:
        records = load_from_json(args.input_json)
        source_label = str(args.input_json)
    else:
        records = fetch_from_bigquery(args.table, args.query_file, args.billing_project)
        source_label = validate_table_id(args.table)

    budgets = build_budgets(records, min_budget=args.min_budget)
    print_summary(budgets)

    if args.dry_run:
        return 0

    rendered = render_terraform(budgets, source_label=source_label)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"\nWrote {len(budgets)} budget resource(s) to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
