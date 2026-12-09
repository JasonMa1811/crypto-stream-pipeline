#!/usr/bin/env bash
# One-time GCP setup. Paste into Google Cloud Shell (https://shell.cloud.google.com):
#
#   curl -sL https://raw.githubusercontent.com/JasonMa1811/crypto-stream-pipeline/main/scripts/setup_gcp.sh | bash -s -- YOUR_PROJECT_ID
#
# It enables the APIs, creates a bucket for Terraform state, a deploy account
# for GitHub Actions (keyless login, see scripts/setup_wif.sh), and a read-only
# account for the dashboard, then prints the one key you need to paste (Streamlit's).
# Safe to run more than once, but each run makes a new dashboard key.
set -euo pipefail

PROJECT="${1:?usage: setup_gcp.sh PROJECT_ID}"
gcloud config set project "$PROJECT" >/dev/null

if [[ "$(gcloud billing projects describe "$PROJECT" --format='value(billingEnabled)')" != "True" ]]; then
  echo "Billing is not turned on for $PROJECT. Pub/Sub and the VM need it (usage stays in the free tier)."
  echo "Turn it on here, then run this again: https://console.cloud.google.com/billing/linkedaccount?project=$PROJECT"
  exit 1
fi

echo "Enabling APIs (takes about a minute)..."
gcloud services enable pubsub.googleapis.com bigquery.googleapis.com compute.googleapis.com \
  artifactregistry.googleapis.com iam.googleapis.com cloudresourcemanager.googleapis.com \
  monitoring.googleapis.com logging.googleapis.com storage.googleapis.com --quiet

BUCKET="${PROJECT}-tfstate"
if ! gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$BUCKET" --location=us-central1 --uniform-bucket-level-access --quiet
  gcloud storage buckets update "gs://$BUCKET" --versioning --quiet
fi

make_sa() {  # name, description
  local email="$1@${PROJECT}.iam.gserviceaccount.com"
  gcloud iam service-accounts describe "$email" >/dev/null 2>&1 || \
    gcloud iam service-accounts create "$1" --display-name="$2" --quiet
  echo "$email"
}

DEPLOYER=$(make_sa crypto-deployer "GitHub Actions deployer for crypto-stream-pipeline")
DASHBOARD=$(make_sa crypto-dashboard "Read-only dashboard for crypto-stream-pipeline")
sleep 10  # new accounts take a moment to appear in IAM

for role in roles/bigquery.admin roles/pubsub.admin roles/compute.admin roles/artifactregistry.admin \
            roles/iam.serviceAccountAdmin roles/iam.serviceAccountUser roles/resourcemanager.projectIamAdmin \
            roles/serviceusage.serviceUsageAdmin roles/monitoring.alertPolicyEditor; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$DEPLOYER" --role="$role" \
    --condition=None --quiet >/dev/null
done
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member="serviceAccount:$DEPLOYER" \
  --role=roles/storage.objectAdmin --quiet >/dev/null

# GitHub Actions gets a keyless login instead of a key file.
curl -sL "https://raw.githubusercontent.com/JasonMa1811/crypto-stream-pipeline/main/scripts/setup_wif.sh" | bash -s -- "$PROJECT"

# Streamlit Community Cloud can't do keyless login, so the read-only dashboard account gets a key.
gcloud iam service-accounts keys create /tmp/dashboard.json --iam-account="$DASHBOARD" --quiet

cat <<MSG

==================================================================
Done. GitHub needs no secret (keyless login). One thing to paste:

Streamlit (Create app > Advanced settings > Secrets), paste this block:
------------------------------------------------------------------
gcp_project = "$PROJECT"
gcp_key_b64 = '''
$(base64 -w 60 /tmp/dashboard.json)
'''
------------------------------------------------------------------
MSG
rm -f /tmp/dashboard.json
