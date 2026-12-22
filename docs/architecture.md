# Architecture Overview

`FinOps-GCP-budgets` reads historical project spend from a GCP **detailed Cloud Billing Export** table in BigQuery and emits trackable **Terraform (`.tf`)** `google_billing_budget` resources—regardless of whether each project was created via Terraform or the GCP Console.

## Data Flow

```mermaid
flowchart LR
    A["BigQuery Detailed Billing Export\n(gcp_billing_export_resource_v1_*)"] --> B1["python/generate_budgets.py"]
    A --> B2["go/main.go"]
    Q["queries/last_90d_spend.sql\n(Shared SQL)"] --> B1
    Q --> B2
    B1 --> C["terraform/budgets.tf"]
    B2 --> C
    C --> D["terraform plan / apply"]
    D --> E["GCP Cloud Billing Budgets\n(1 per project)"]
```

## Key Design Choices

- **Uses `project.number` from BigQuery:** The GCP Billing Budget API requires `projects/{project_number}` rather than `project_id`. Pulling `project.number` directly from the export avoids extra Resource Manager API calls and covers Console-created projects automatically.
- **Shared SQL query (`queries/last_90d_spend.sql`):** Computes net spend (`cost + credits`) over the last 90 days so budgets align with `credit_types_treatment = "INCLUDE_ALL_CREDITS"`.
- **Python & Go parity:** Both CLIs share the same flags, validation rules, rounding (`ceil(90d / 3)`), and HCL output format—verified on every PR by GitHub Actions (`.github/workflows/ci.yml`).
- **Budget rules (v1):**
  - **Active projects (`90_day_total > 0`):** `MONTH` calendar period, `max(ceil(90_day_total / 3), min_budget)` units, 4 thresholds (`50%`, `90%`, `100%` `CURRENT_SPEND`, and `100%` `FORECASTED_SPEND`).
  - **Zero-spend projects (`90_day_total <= 0`):** `min_budget` (default `1` currency unit), single threshold (`100%` `CURRENT_SPEND`).
  - Notifications (`all_updates_rule`) are intentionally omitted in v1.

## FinOps Framework Mapping

Per the [FinOps Foundation Framework](https://www.finops.org/framework/):
- **Phases:** **Inform** (90-day historical baseline visibility) and **Operate** (automated IaC budget provisioning and ongoing threshold tracking).
- **Domain:** **Quantify Business Value**
- **Capability:** **Budgeting** (*Set Budgets* and *Track and Manage Budgets*)
