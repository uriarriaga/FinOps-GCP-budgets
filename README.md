# FinOps-GCP-budgets

> **Status: Real-world GCP testing pending** — Unit tests, linters, HCL parity checks, and `terraform validate` pass in CI, but this repository has not yet been tested against a live BigQuery Cloud Billing Export or applied to a real GCP billing account.

Generate trackable **Terraform (`.tf`)** monthly billing budgets for every project under a GCP Billing Account—whether created via Terraform or the GCP Console—using the last **90 days** of usage from your **detailed BigQuery Cloud Billing Export** (`gcp_billing_export_resource_v1_*`).

The repository provides **both a Python CLI and a Go CLI** with identical behavior, flags, and generated HCL output, so you can choose whichever runtime fits your environment best.

## FinOps Framework Alignment

In the official [FinOps Foundation Framework](https://www.finops.org/framework/), **`Inform`, `Optimize`, and `Operate`** are **Phases** of the FinOps lifecycle (iterative stages rather than standalone pillars). This project maps to:

- **Phases:**
  - **Operate** *(primary execution & governance)* — Automates repeatable budget creation as version-controlled Terraform IaC and sets ongoing thresholds to continuously track spend against targets (actual and forecasted).
  - **Inform** *(baseline visibility)* — Queries the last 90 days of net spend from the detailed BigQuery billing export to understand historical project usage before setting budgets.
- **Domain:** **Quantify Business Value**
- **Capability:** [**Budgeting**](https://www.finops.org/framework/capabilities/) — Specifically *Set Budgets* (creating project-level spending boundaries) and *Track and Manage Budgets* (defining budget-to-actual and budget-to-forecast variance thresholds).

## Budget Rules (v1)

Each generated `google_billing_budget` resource uses `projects/<project_number>` (from BigQuery, so it works for both Console- and Terraform-managed projects) with `calendar_period = "MONTH"`. Notifications (`all_updates_rule`) are intentionally omitted in v1.

- **Active projects (`90_day_total > 0`):**
  - Budget amount = `max(ceil(90_day_total / 3), min_budget)` currency units.
  - **4 thresholds:** `50%` actual (`CURRENT_SPEND`), `90%` actual (`CURRENT_SPEND`), `100%` actual (`CURRENT_SPEND`), and `100%` forecast (`FORECASTED_SPEND`).
- **Zero-spend projects (`90_day_total <= 0`):**
  - Budget amount = `min_budget` (default **`1`** currency unit).
  - **1 threshold only:** `100%` actual (`CURRENT_SPEND`, alerting when spend reaches 1 currency unit).

> Future improvements to the budget calculation methodology are tracked in [Issue #1](https://github.com/uriarriaga/FinOps-GCP-budgets/issues/1).

## Documentation

- [docs/architecture.md](docs/architecture.md) — Data flow, design choices, and FinOps Framework mapping.
- [docs/gcp-setup.md](docs/gcp-setup.md) — Step-by-step GCP billing export, IAM, and Terraform setup guide.
- [tests/README.md](tests/README.md) — Offline unit test, linter, and CI validation guide.

## Project Structure

```text
FinOps-GCP-budgets/
├── docs/
│   ├── architecture.md             # Data flow, design choices & FinOps mapping
│   └── gcp-setup.md                # Detailed billing export, IAM & apply guide
├── queries/
│   └── last_90d_spend.sql          # Shared BigQuery SQL query (detailed export)
├── python/
│   ├── requirements.txt
│   └── generate_budgets.py         # Python CLI
├── tests/
│   ├── README.md
│   └── test_generate_budgets.py    # Python unit tests (no live GCP required)
├── go/
│   ├── go.mod
│   ├── main.go                     # Go CLI
│   └── main_test.go                # Unit tests (no live GCP required)
├── terraform/
│   ├── versions.tf
│   ├── variables.tf
│   └── terraform.tfvars.example
└── examples/
    └── sample_billing_export.json  # Offline fixture for testing
```

## Prerequisites & IAM Permissions

- **Authentication:** Run `gcloud auth application-default login` (or configure `GOOGLE_APPLICATION_CREDENTIALS`).
- **To run the generator (Python or Go):**
  - `roles/bigquery.jobUser` on the project running the query.
  - `roles/bigquery.dataViewer` on the billing export dataset.
- **To apply Terraform:**
  - `roles/billing.costsManager` or `roles/billing.admin` on the Billing Account.

## Usage

### Option 1: Python CLI

```bash
pip install -r python/requirements.txt

# Generate from BigQuery (detailed billing export)
python python/generate_budgets.py \
  --table my-billing-project.billing_export.gcp_billing_export_resource_v1_012345_6789AB_CDEF01

# Offline dry run with sample fixture
python python/generate_budgets.py \
  --input-json examples/sample_billing_export.json \
  --dry-run

# Run unit tests
python -m unittest discover -s tests -p "test_*.py" -v
```

### Option 2: Go CLI

```bash
cd go
go mod tidy

# Generate from BigQuery (detailed billing export)
go run . \
  --table my-billing-project.billing_export.gcp_billing_export_resource_v1_012345_6789AB_CDEF01

# Offline dry run with sample fixture
go run . \
  --input-json ../examples/sample_billing_export.json \
  --dry-run

# Run unit tests
go test -v ./...

# Build a standalone binary
go build -o finops-gcp-budgets .
```

### Common Flags

| Flag | Default | Description |
| --- | --- | --- |
| `--table` | *(mutually exclusive)* | Full BigQuery detailed billing export table ID (`project.dataset.gcp_billing_export_resource_v1_*`). |
| `--input-json` | *(mutually exclusive)* | Path to a JSON array of project spend records (offline mode). |
| `--query-file` | `queries/last_90d_spend.sql` | Path to the SQL template file. |
| `--billing-project` | ADC default | GCP project ID used to execute the BigQuery query job. |
| `--min-budget` | `1` | Minimum budget floor in integer currency units (also used for zero-spend projects). |
| `--output` | `terraform/budgets.tf` | Output Terraform file path. |
| `--dry-run` | `false` | Print summary table without writing `budgets.tf`. |

## Apply the Generated Terraform

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your billing_account_id

terraform init
terraform plan
terraform apply
```

## Security

Do not commit service account keys (`*.json`), `.env` files, `terraform.tfvars`, Terraform state files (`*.tfstate*`), or any credentials to this repository.

## License

This project is licensed under the [MIT License](LICENSE).

## Contact Me

Have questions, feedback, or suggestions? Feel free to reach out at [pumasuriel@gmail.com](mailto:pumasuriel@gmail.com) or open an issue in this repository.
