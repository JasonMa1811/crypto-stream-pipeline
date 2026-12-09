# Keyless login from GitHub Actions to Google Cloud

This repo's workflows (deploy, dbt, backfill) log in to Google Cloud **without a stored key**.
This page explains how that works in plain words, then shows how to set it up yourself for another repo.

## 1. The problem with keys

Before, GitHub had a secret called `GCP_SA_KEY`: a JSON file for the `crypto-deployer` service account.

Think of it as a **password that never expires**. Anyone who sees it (in a screenshot, a log, a copy-paste)
can act as that account from any computer, for years, until someone deletes the key. Google
itself [recommends avoiding these keys](https://cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys).

## 2. The idea: show an ID card, get a day pass

Workload Identity Federation (WIF) works like a building with a security desk:

| Real life | In this setup |
|---|---|
| You show your **company ID card** at the desk | The GitHub job shows a signed **OIDC token** |
| The card is printed by your employer, so it can't be faked | The token is signed by GitHub (`token.actions.githubusercontent.com`) |
| The desk keeps a **guest list** | The **workload identity pool** |
| The desk only trusts cards from certain companies | The **provider** (trusts GitHub's signature) |
| Rule: "only staff from team X" | The **attribute condition** (only this repo) |
| You get a **visitor badge** valid for today | Google gives a **1-hour access token** |
| The badge lets you into one office | You may **impersonate** one service account (`crypto-deployer`) |

Nothing is stored that could leak. The token is made fresh for each job and expires within minutes.
The visitor badge expires after one hour.

**OIDC** (OpenID Connect) is just the standard format for that ID card. It's a small signed JSON message.
Here are the parts that matter. You can see a real one in the logs of the `gcp-login-check` workflow.

```json
{
  "iss": "https://token.actions.githubusercontent.com",
  "repository": "JasonMa1811/crypto-stream-pipeline",
  "repository_owner_id": "126077536",
  "ref": "refs/heads/main",
  "sub": "repo:JasonMa1811/crypto-stream-pipeline:ref:refs/heads/main",
  "exp": 1765250000
}
```

## 3. The four pieces

All four live in [`infra/terraform/wif.tf`](../infra/terraform/wif.tf).

**Pool**: a container for outside identities, like a guest list. On its own it lets nobody in.

**Provider**: tells the pool *whose* ID cards to trust (GitHub's) and how to read them.
The **attribute mapping** copies fields from the token into names Google can write rules about.
In SQL terms, it's a `SELECT`:

```sql
SELECT sub        AS google_subject,
       repository AS attribute_repository,
       ref        AS attribute_ref
FROM   github_token
```

**Attribute condition**: the bouncer. It's a `WHERE` clause that every token must pass, or it gets turned away:

```sql
WHERE repository = 'JasonMa1811/crypto-stream-pipeline'
  AND repository_owner_id = '126077536'   -- a fixed number, so a look-alike account can't sneak in
```

Without this, *any* GitHub repo in the world could present a valid GitHub token. That's why it matters most.

**Service account impersonation**: a permission on `crypto-deployer` called `roles/iam.workloadIdentityUser`, given to
`principalSet://.../attribute.repository/JasonMa1811/crypto-stream-pipeline`. In plain words: "jobs from this repo may
act as crypto-deployer". The job then has exactly the permissions crypto-deployer has, and no more.

## 4. What happens in a workflow run

1. The workflow has `permissions: id-token: write`, so the job is allowed to ask GitHub for a token.
2. [`google-github-actions/auth`](https://github.com/google-github-actions/auth) (wrapped in
   [`.github/actions/gcp-login`](../.github/actions/gcp-login/action.yml)) sends the token to Google's STS
   (Security Token Service).
3. STS checks the signature, the provider, and the condition, then returns a short-lived token.
4. The IAM Credentials API swaps that for a 1-hour token as `crypto-deployer`.
5. gcloud, Terraform, dbt (`method: oauth`) and the Python BigQuery client all pick it up automatically.

The provider path and service account email in `action.yml` are **not secrets**. They only say *where* to log in.
Someone who copies them still can't get in, because their token says a different repository.

## 5. Why one step was done by hand

Terraform runs inside GitHub Actions. GitHub Actions needs this login to exist before it can run Terraform.
It's a chicken-and-egg problem, so [`scripts/setup_wif.sh`](../scripts/setup_wif.sh) creates the pieces once with gcloud.
Then the `import` blocks in `wif.tf` tell Terraform "these already exist, take them over". From then on, changes go
through Terraform like everything else.

## 6. Do it yourself (for example, for your job-market repo)

You need: a GCP project you own, the GitHub repo name, and a service account the workflow should act as.

**Step 1: find your repo owner's id** (a number that never changes):
open `https://api.github.com/users/YOUR_GITHUB_NAME` and copy `"id"`.

**Step 2: in Cloud Shell, set four names:**

```bash
PROJECT=my-data-jobs
REPO=YourName/your-repo
OWNER_ID=123456
SA=your-deployer@${PROJECT}.iam.gserviceaccount.com
NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
```

**Step 3: turn on the two APIs that do the token swap:**

```bash
gcloud services enable iamcredentials.googleapis.com sts.googleapis.com
```

**Step 4: create the pool.** Skip this if it already exists. One pool can hold many repos.

```bash
gcloud iam workload-identity-pools create github --location=global --display-name="GitHub Actions"
```

**Step 5: create a provider with the bouncer rule.** Use one provider per repo, so each has its own rule.

```bash
gcloud iam workload-identity-pools providers create-oidc my-repo --location=global \
  --workload-identity-pool=github \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition="assertion.repository == '${REPO}' && assertion.repository_owner_id == '${OWNER_ID}'"
```

**Step 6: let that repo act as the service account:**

```bash
gcloud iam service-accounts add-iam-policy-binding $SA --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/${NUMBER}/locations/global/workloadIdentityPools/github/attribute.repository/${REPO}"
```

**Step 7: change the workflow.** Add the permission, and swap the key step for this:

```yaml
permissions:
  contents: read
  id-token: write

# ...in steps:
- uses: google-github-actions/auth@v2
  with:
    project_id: my-data-jobs
    workload_identity_provider: projects/NUMBER/locations/global/workloadIdentityPools/github/providers/my-repo
    service_account: your-deployer@my-data-jobs.iam.gserviceaccount.com
```

If you use dbt with BigQuery, set `method: oauth` in `profiles.yml` (instead of `service-account` + `keyfile`).

**Step 8: run the workflow and check it's green.** If it fails, see "When it breaks" below.

**Step 9: delete the old key and secret.**

```bash
gcloud iam service-accounts keys list --iam-account=$SA --managed-by=user
gcloud iam service-accounts keys delete KEY_ID --iam-account=$SA
```

Then delete the secret in GitHub under Settings → Secrets and variables → Actions.

## 7. When it breaks

| Error message contains | Usually means |
|---|---|
| `Unable to get ACTIONS_ID_TOKEN_REQUEST_URL` | The workflow is missing `permissions: id-token: write` |
| `The given credential is rejected by the attribute condition` | Repo name or owner id in the condition doesn't match (it's case-sensitive) |
| `Permission 'iam.serviceAccounts.getAccessToken' denied` | Step 6 is missing, or the `principalSet` repo name is wrong |
| `invalid_target` / `pool not found` | Wrong project *number* (not the project id) in the provider path |
| New setup fails, but works 5 minutes later | IAM changes take a few minutes to spread |

## 8. Where keys still exist

The Streamlit dashboard still uses a key for `crypto-dashboard`, because Streamlit Community Cloud can't issue OIDC tokens.
That account can only *read* the two crypto datasets, so a leak would expose public market prices and nothing else.
