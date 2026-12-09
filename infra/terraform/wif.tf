# ---------------- Keyless login for GitHub Actions (Workload Identity Federation) ----------------
# Plain-English version: docs/keyless-login.md
#
#   GitHub job --(OIDC token: "I am repo X, branch Y")--> Google STS --(checks pool + provider rules)-->
#   1-hour access token for crypto-deployer. No long-lived key exists anywhere.
#
# scripts/setup_wif.sh creates these once with gcloud (Terraform can't log in to create its own
# login). The import blocks below then adopt them, so from here on they are managed as code.

locals {
  github_repo       = "JasonMa1811/crypto-stream-pipeline"
  github_owner_id   = "126077536" # never changes, even if the account is renamed
  deployer_sa_email = "crypto-deployer@${var.project_id}.iam.gserviceaccount.com"
  wif_pool_id       = "github"
  wif_provider_id   = "github-actions"
}

resource "google_project_service" "wif" {
  for_each           = toset(["iamcredentials.googleapis.com", "sts.googleapis.com"])
  service            = each.value
  disable_on_destroy = false
}

# The POOL: a "guest list" container for outside identities that may enter this project.
import {
  to = google_iam_workload_identity_pool.github
  id = "projects/${var.project_id}/locations/global/workloadIdentityPools/github"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = local.wif_pool_id
  display_name              = "GitHub Actions"
  description               = "Identities from GitHub Actions"
}

# The PROVIDER: says "trust ID cards signed by GitHub" and which ones are accepted.
import {
  to = google_iam_workload_identity_pool_provider.github
  id = "projects/${var.project_id}/locations/global/workloadIdentityPools/github/providers/github-actions"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = local.wif_provider_id
  display_name                       = "GitHub OIDC"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  # Copy fields from GitHub's token into Google attributes we can write rules about.
  attribute_mapping = {
    "google.subject"             = "assertion.sub"
    "attribute.repository"       = "assertion.repository"
    "attribute.repository_owner" = "assertion.repository_owner"
    "attribute.ref"              = "assertion.ref"
  }

  # The bouncer: any token not from this repo (and this owner) is rejected at the door.
  attribute_condition = "assertion.repository == '${local.github_repo}' && assertion.repository_owner_id == '${local.github_owner_id}'"
}

# SA IMPERSONATION: jobs from this repo may "act as" crypto-deployer, and nothing else may.
resource "google_service_account_iam_member" "github_deployer" {
  service_account_id = "projects/${var.project_id}/serviceAccounts/${local.deployer_sa_email}"
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${local.github_repo}"
}
