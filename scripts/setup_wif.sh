#!/usr/bin/env bash
# One-time: let GitHub Actions log in to GCP WITHOUT a key (Workload Identity Federation).
# Paste into Google Cloud Shell (https://shell.cloud.google.com):
#
#   curl -sL https://raw.githubusercontent.com/JasonMa1811/crypto-stream-pipeline/main/scripts/setup_wif.sh | bash -s -- YOUR_PROJECT_ID
#
# Why a script and not Terraform? Terraform runs in GitHub Actions, and GitHub Actions needs this
# login to exist before it can run anything. So we create it once by hand; Terraform (infra/terraform/wif.tf)
# adopts it afterwards. Safe to run more than once. Deletes nothing. Explained in docs/keyless-login.md.
set -euo pipefail

PROJECT="${1:?usage: setup_wif.sh PROJECT_ID}"
REPO="JasonMa1811/crypto-stream-pipeline"   # the ONLY repo allowed in
OWNER_ID="126077536"                         # GitHub's fixed number for the repo owner
POOL="github"
PROVIDER="github-actions"
SA="crypto-deployer@${PROJECT}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT" >/dev/null
NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')

echo "1/5 Turning on the token-exchange APIs..."
gcloud services enable iamcredentials.googleapis.com sts.googleapis.com --quiet

echo "2/5 Creating the pool (a guest list for outside identities)..."
gcloud iam workload-identity-pools describe "$POOL" --location=global >/dev/null 2>&1 || \
  gcloud iam workload-identity-pools create "$POOL" --location=global \
    --display-name="GitHub Actions" --description="Identities from GitHub Actions" --quiet

echo "3/5 Creating the provider (trust GitHub's ID cards, but only from $REPO)..."
CONDITION="assertion.repository == '${REPO}' && assertion.repository_owner_id == '${OWNER_ID}'"
MAPPING="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.repository_owner=assertion.repository_owner,attribute.ref=assertion.ref"
gcloud iam workload-identity-pools providers describe "$PROVIDER" --location=global \
    --workload-identity-pool="$POOL" >/dev/null 2>&1 || \
  gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" --location=global \
    --workload-identity-pool="$POOL" --display-name="GitHub OIDC" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="$MAPPING" --attribute-condition="$CONDITION" --quiet

echo "4/5 Letting jobs from $REPO act as $SA..."
gcloud iam service-accounts add-iam-policy-binding "$SA" --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/${NUMBER}/locations/global/workloadIdentityPools/${POOL}/attribute.repository/${REPO}" \
  --quiet >/dev/null

echo "5/5 Letting Terraform (running as $SA) look after the pool from now on..."
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" \
  --role=roles/iam.workloadIdentityPoolAdmin --condition=None --quiet >/dev/null

cat <<MSG

==================================================================
Done. Nothing to paste anywhere. GitHub workflows log in with:
  workload_identity_provider: projects/${NUMBER}/locations/global/workloadIdentityPools/${POOL}/providers/${PROVIDER}
  service_account:            ${SA}

Old keys still on ${SA} (delete them once the workflows are green on the keyless login):
$(gcloud iam service-accounts keys list --iam-account="$SA" --managed-by=user --format='table(name.basename(), validAfterTime.date())')
==================================================================
MSG
