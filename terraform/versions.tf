terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0.0"
    }
  }
}

provider "google" {
  # Required for some billing API calls when using user credentials.
  # Uncomment and set billing_project if Terraform reports a quota project error.
  # billing_project       = var.quota_project_id
  # user_project_override = true
}
