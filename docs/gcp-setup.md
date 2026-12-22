# GCP Setup Guide

Follow these steps to run `FinOps-GCP-budgets` against a real GCP Billing Account.

## 1. Enable the Detailed Cloud Billing Export

In the GCP Console under **Billing → Billing export → BigQuery export**, enable **Detailed usage cost** export. This creates a table named:

```text
<billing-project>.<dataset>.gcp_billing_export_resource_v1_<BILLING_ACCOUNT_ID>
```

Replace dashes (`-`) in your Billing Account ID with underscores (`_`). For example, `012345-6789AB-CDEF01` becomes `gcp_billing_export_resource_v1_012345_6789AB_CDEF01`.

## 2. Grant Required IAM Roles

| Purpose | Role | Scope |
| --- | --- | --- |
| Run BigQuery query job (Python/Go CLI) | `roles/bigquery.jobUser` | Query execution project |
| Read billing export table | `roles/bigquery.dataViewer` | Billing export dataset |
| Create/update budgets with Terraform | `roles/billing.costsManager` or `roles/billing.admin` | Billing Account |

## 3. Authenticate Locally

```bash
gcloud auth application-default login
```

Or point `GOOGLE_APPLICATION_CREDENTIALS` to a service account key file (never commit key files to git).

## 4. Generate `terraform/budgets.tf`

Dry run first to inspect the calculated budgets:

```bash
# Python
python python/generate_budgets.py \
  --table my-billing-project.billing_export.gcp_billing_export_resource_v1_012345_6789AB_CDEF01 \
  --dry-run

# Go
cd go
go run . \
  --table my-billing-project.billing_export.gcp_billing_export_resource_v1_012345_6789AB_CDEF01 \
  --dry-run
```

Remove `--dry-run` to write `terraform/budgets.tf`.

## 5. Review and Apply Terraform

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Set billing_account_id in terraform.tfvars (never commit terraform.tfvars)

terraform init
terraform plan
terraform apply
```

> **Tip:** If Terraform reports a quota project error when calling the Billing Budgets API with user credentials, uncomment `billing_project` and `user_project_override = true` in `terraform/versions.tf`.
