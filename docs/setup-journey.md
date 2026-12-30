# Setup journey

This document describes the end-to-end journey for deploying Mistral Review
on your own GitHub account and Mistral workspace. It distinguishes steps that
can be automated from steps that require manual confirmation, and records
which steps have been validated and which remain untested.

## Prerequisites

| Requirement | Why |
| --- | --- |
| GitHub account (personal or organization) | Hosts the private GitHub App and the reviewed repositories |
| Mistral account with a workspace | Hosts the worker deployment, secrets, webhook and trigger |
| Mistral workspace with **Pay As You Go activated or an Enterprise plan** | Required to deploy workers on Mistral Apps / Workflows; a subscription alone is not enough ([managed deployment quotas](https://docs.mistral.ai/studio/deployments/managed/workflows/quotas)) |
| `mistral` CLI installed and authenticated | Worker deployment, log reading |
| `bun` (pinned by `packageManager`) | JavaScript workspace install |
| `uv` | Python workspace install |
| `python3` (3.12+) | Release packaging script (stdlib only) |

No Go toolchain is required. The release packaging script is pure Python
stdlib.

## Journey overview

```text
1. Download the published release assets and verify the SHA256 checksum before extraction
2. Install dependencies (bun + uv)
3. Run local checks (bun run check)
4. Configure allowlists (ALLOWED_REPOSITORIES, ALLOWED_TRIGGER_AUTHORS)
5. Create the private GitHub App via manifest (browser confirmation)
6. Exchange the manifest code for credentials (local API call)
7. Deploy the worker (mistral deploy --from-disk, or mistral apps deploy)
8. Create workspace secrets (Studio or API)
9. Bind secrets to the deployment (API PATCH, merge with existing)
10. Create the Mistral webhook (API or Studio)
11. Create the trigger (API or Studio)
12. Update the GitHub App webhook URL (Studio or API PATCH)
13. Install the GitHub App on chosen repositories (browser confirmation)
14. Verify end-to-end (test PR + mention)
```

## Step details

### 1. Obtain the source

The recommended path is the official CLI,
[github.com/mistral-review/cli](https://github.com/mistral-review/cli): it
downloads the worker release, verifies its SHA256 digest before extraction
and guides the rest of this journey.

To obtain the source manually, download the two assets of a published release
from the [releases page](https://github.com/mistral-review/workflow/releases)
and verify the SHA256 digest **before extracting** (replace `X.Y.Z` with the
version you downloaded):

```bash
curl -fsSL -o mistral-review-workflow_X.Y.Z.tar.gz \
  https://github.com/mistral-review/workflow/releases/download/vX.Y.Z/mistral-review-workflow_X.Y.Z.tar.gz
curl -fsSL -o checksums.txt \
  https://github.com/mistral-review/workflow/releases/download/vX.Y.Z/checksums.txt
shasum -a 256 -c checksums.txt   # must report OK before extracting
mkdir mistral-review && tar -xzf mistral-review-workflow_X.Y.Z.tar.gz -C mistral-review
cd mistral-review
```

The archive extracts without a wrapping directory. `mistral.json` is at the
root, ready for `mistral apps deploy`. `checksums.txt` is a separate asset
containing the archive's SHA256 in `sha256sum` format. Building the archive
locally from a clone remains available for development; see
[release-contract.md](release-contract.md).

### 2. Install dependencies

```bash
bun run install-all
```

This installs both the Bun (JavaScript) and uv (Python) workspaces using the
repository wrappers, which pin the correct tool versions and package indexes.

### 3. Run local checks

```bash
bun run check
```

This runs the type checker and the full test suite for the worker. All tests
run offline; no Mistral or GitHub credentials are needed.

### 4. Configure allowlists (required before deploying)

The default configuration **refuses every event**. Two allowlists fail
closed while empty:

```bash
# .env (or workspace secrets for the deployed worker)
ALLOWED_REPOSITORIES=your-login/your-repo
ALLOWED_TRIGGER_AUTHORS=your-login,your-teammate
```

- `ALLOWED_REPOSITORIES`: CSV of `owner/repo` allowed to trigger reviews.
  `*` accepts all repositories (explicit opt-out).
- `ALLOWED_TRIGGER_AUTHORS`: CSV of GitHub logins allowed to trigger
  reviews. `*` accepts all authors (explicit opt-out).

Additional optional settings:

| Setting | Default | Effect |
| --- | --- | --- |
| `TRIGGER_EVENTS` | `issue_comment` | Add `pull_request` to enable PR-opened/synchronize triggers |
| `TRIGGER_ACTIONS` | `created` | Actions to accept (CSV) |
| `TRIGGER_KEYWORD` | `@mistral-review` | Required mention, matched as a standalone token; `*` disables the filter |
| `GITHUB_APP_BOT_LOGIN` | `mistral-review[bot]` | Update to `<your-app-slug>[bot]` after app creation |

### 5. Create the private GitHub App (browser)

Create a GitHub App from the manifest flow documented in the
[GitHub Apps documentation](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest).
The manifest requests:

- Permissions: `contents: read`, `issues: write`, `pull_requests: write`
- Events: `issue_comment`, `pull_request`
- `public: false` (private app)

**Manual step**: browser confirmation is required. No CLI can bypass it.

Use a temporary webhook URL (e.g. `https://example.com/github/webhook`)
initially; it will be updated in step 12 once the Mistral webhook exists.

### 6. Exchange the manifest code (local API call)

```bash
CODE=<code-from-callback>
curl --fail --silent --show-error \
  -X POST \
  -H 'Accept: application/vnd.github+json' \
  -H 'X-GitHub-Api-Version: 2022-11-28' \
  "https://api.github.com/app-manifests/${CODE}/conversions" \
  --output github-app-credentials.json
```

The response contains `id`, `slug`, `client_id`, `client_secret`,
`webhook_secret` and `pem`. Store the PEM in a file with mode `600`.
Update `GITHUB_APP_BOT_LOGIN` from the real slug (typically `<slug>[bot]`).

**Important**: the `webhook_secret` is generated by GitHub and cannot be
chosen in advance. It is used only for the Mistral webhook, never bound to
the worker.

### 7. Deploy the worker

The recommended path is to deploy directly from the local disk, without
pushing a commit first:

```bash
mistral deploy --from-disk
```

**Not yet validated**: `--from-disk` is described as experimental in the
Mistral CLI documentation and has not been tested against a live workspace.
The behavior of the CLI on a manifest without a `deployment` block — whether
it prompts for a target, fails, or creates one — has not been verified.
See [setup-limitations.md](setup-limitations.md).

The alternative is `mistral apps deploy`, which deploys the pushed commit.
Commit and push first, then run it. Its first-run behavior on a manifest
without a `deployment` block is equally unvalidated.

### 8. Create workspace secrets

In Mistral Studio **Secrets Manager**, create two workspace secrets:

| Secret name | Value |
| --- | --- |
| `mistral-review-github-app-id` | The numeric GitHub App ID |
| `mistral-review-github-app-private-key` | The PEM content |

Also create secrets for any non-default review settings (`ALLOWED_REPOSITORIES`,
`ALLOWED_TRIGGER_AUTHORS`, `GITHUB_APP_BOT_LOGIN`, etc.) so they are applied
to the deployment.

**Manual step**: secret values are entered in Studio or set via API. Never
paste them in chat or commit them.

### 9. Bind secrets to the deployment

The Mistral API's `PATCH` on a deployment replaces the entire
`spec.secrets` list. Always read the current deployment, merge, then PATCH
the complete list. See [setup-limitations.md](setup-limitations.md) for the
idempotence limits of this operation.

### 10. Create the Mistral webhook

Create a Mistral webhook with the `webhook_secret` returned by GitHub in
step 6. The exact API payload shape has **not** been validated against the
live API — see [setup-limitations.md](setup-limitations.md). The Studio UI
is the recommended path.

### 11. Create the trigger

Create a trigger that starts the `mistral-review` workflow when the webhook
receives an event. The trigger's `action.primitive_id` is the **workflow**
name (`mistral-review`), not the deployment name. Event filtering deliberately
remains in the Python activity: do not add Mistral-side filters that would
bypass allowlists and anti-loop checks.

### 12. Update the GitHub App webhook URL

In the GitHub App settings, replace the temporary webhook URL with the
Mistral webhook URL from step 10. Keep the content type as JSON and the same
secret.

**Manual step** (default): done in the GitHub App settings UI.

API alternative: `PATCH /app/hook/config` with a JWT signed by the app PEM
(`RS256`, `iat` in the recent past, expiration under 10 minutes). This
endpoint has **not** been tested against the live GitHub API.

### 13. Install the GitHub App (browser)

Open `https://github.com/apps/<slug>/installations/new` and select the
account and repositories. **Manual step**: browser confirmation required.
Install only on the repositories listed in `ALLOWED_REPOSITORIES`.

### 14. Verify end-to-end

1. Create a test PR on an installed repository.
2. Comment `@mistral-review` on the PR (or `@mistral-review security`).
3. Verify:
   - A status comment appears (starting, then running, then completed).
   - Inline comments appear on the diff (if findings exist).
   - A summary comment is posted.
   - A redelivery of the same event does not create duplicates.
   - An event from a non-allowed author is ignored without a model call.
   - An event from a non-allowed repository is ignored without a model call.

## What is automated vs manual

| Step | Automated | Manual |
| --- | --- | --- |
| Release download + SHA256 verification | Yes | |
| Dependency install | Yes | |
| Local checks | Yes | |
| Allowlist configuration | | Edit `.env` / secrets |
| GitHub App creation | | Browser confirmation |
| Code exchange | Yes (curl) | |
| Worker deployment | Yes (`mistral deploy --from-disk`) | Target confirmation |
| Secret creation | | Studio or API |
| Secret binding | Yes (API PATCH) | Merge verification |
| Webhook creation | | Studio (recommended) or API |
| Trigger creation | | Studio (recommended) or API |
| Webhook URL update | | Studio (default) or API |
| App installation | | Browser confirmation |
| End-to-end test | | Test PR + mention |

## Validation status

See [setup-limitations.md](setup-limitations.md) for the full list of what
has been tested locally and what remains unvalidated against live GitHub and
Mistral resources.
