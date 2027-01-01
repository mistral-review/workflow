# Mistral Review Workflow

A self-hosted AI code review worker that runs on your own GitHub account and
Mistral workspace. The worker code, credentials and GitHub App live in your
own accounts; the diff and file context are sent to the Mistral API for
analysis, so code content is processed by Mistral (the AI provider), not by
the repository maintainer.

## How it works

```text
GitHub event (mention or PR update)
  -> Mistral webhook (signature verified)
  -> Mistral trigger (start_workflow)
  -> Worker workflow:
       filter event (allowlists, anti-loop, keyword)
       -> fetch PR diff and file context from GitHub
       -> analyze with Mistral model
       -> publish status, inline comments, summary
  -> GitHub PR comments
```

The worker is a Python application deployed on Mistral Apps (Workflows
platform). It uses a private GitHub App that you create and own. The
repository maintainer never sees your code, credentials, or review data;
Mistral processes the diff and file content sent for analysis.

## Quick start

**Prerequisites**: a GitHub account and a Mistral workspace with **Pay As You
Go activated or an Enterprise plan** — a subscription alone is not enough to
deploy workers (see
[Managed deployment quotas](https://docs.mistral.ai/studio/deployments/managed/workflows/quotas)).

The recommended installation path is the official CLI,
[github.com/mistral-review/cli](https://github.com/mistral-review/cli): it
downloads the worker release, verifies its SHA256 digest before extraction
and guides the provisioning. See its README for installation.

To install manually, download the two assets of a published release
(`mistral-review-workflow_X.Y.Z.tar.gz` and `checksums.txt`) from the
[releases page](https://github.com/mistral-review/workflow/releases) and
verify the SHA256 digest **before extracting** (replace `X.Y.Z` with the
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

Prerelease artifacts such as `0.3.0-rc.1` use the exact version in their tag
and asset names and are **exact-pin only**; never substitute `latest`. The
CLI's automatic discovery remains stable-only. See the
[release contract](docs/release-contract.md) for compatibility-marker
semantics and the local-only validation boundary.

Building the archive locally from a clone remains available for development
(see [Creating a release archive](#creating-a-release-archive)).

Then:

1. **Install dependencies and run checks**:

   ```bash
   bun run install-all
   bun run check
   ```

2. **Configure allowlists before deploying.** The default configuration
   refuses every event: `ALLOWED_REPOSITORIES` and `ALLOWED_TRIGGER_AUTHORS`
   fail closed while empty. See [docs/setup-journey.md](docs/setup-journey.md)
   for the full deployment procedure.

## Repository layout

| Path | Description |
| --- | --- |
| `apps/worker/` | Python worker: workflow, activities, GitHub client, filters |
| `packages/py/env/` | Typed settings (pydantic-settings + workspace secrets) |
| `packages/py/utils/` | Shared Mistral SDK clients, logging, telemetry |
| `prompts/` | Versioned review/security defaults, manifest, and deployment-local override contract |
| `deploy/docker/` | Worker Dockerfile |
| `tools/` | Build, install, release packaging and workflow test runner |
| `tools/release.py` | Release archive builder (Python stdlib, whitelist-based) |
| `tools/test_workflow.py` | Workflow test runner (starts a real worker, executes via the API) |
| `docs/` | Release contract, setup journey, known limitations |
| `mistral.json` | App manifest (portable, no deployment target) |

## Documentation

- [Release contract](docs/release-contract.md) — archive format, checksums,
  environment variable reference
- [Custom prompts](docs/custom-prompts.md) — independent general/security
  overlays, validation, runtime contract, harness wiring, and the later CLI flow
- [Setup journey](docs/setup-journey.md) — step-by-step deployment guide
- [Setup limitations](docs/setup-limitations.md) — what is tested, what is
  not, known friction points

## Custom review prompts

The worker supports independent deployment-administrator overlays at
`prompts/custom/review.md` and `prompts/custom/security.md`, with explicit
non-default `*_PROMPT_PATH` settings taking precedence. Built-in defaults stay
unchanged and render byte-identically; invalid overlays fail closed, and custom
rendering appends a fixed runtime contract. Release archives contain the
defaults and `prompts/manifest.json` but refuse `prompts/custom/` content.
See [the customization guide](docs/custom-prompts.md) for validation, security,
quality/token tradeoffs, and which CLI commands remain pending in cli #12.

## Development

```bash
bun run install-all   # Install both workspaces
bun run check         # Typecheck + test everything
bun run lock          # Refresh uv.lock

# Lint, formatting and type checks (the same commands CI enforces):
bash tools/uv.sh run --no-sync ruff check .          # Ruff lint
bash tools/uv.sh run --no-sync ruff format --check . # Ruff formatting
bash tools/uv.sh run --no-sync ty check --project apps/worker apps/worker/src # ty type check
shellcheck tools/*.sh tests/regression/*.sh          # ShellCheck
actionlint .github/workflows/*.yml                   # workflow lint
zizmor --min-severity medium .github/workflows/      # workflow security
WORKER_COVERAGE=1 bash tools/run-worker-tests.sh     # tests + coverage gate
```

### Creating a release archive

```bash
# Build the archive and its external checksums file.
# Version is parameterizable (stable X.Y.Z or exact-pin SemVer prerelease).
python3 tools/release.py create --version 0.1.0 --out dist/
# -> dist/mistral-review-workflow_0.1.0.tar.gz  (mistral.json at root)
# -> dist/checksums.txt                          (sha256sum format, external)

# Verify an existing archive against the contract.
python3 tools/release.py verify --archive dist/mistral-review-workflow_0.1.0.tar.gz

# Exact-pin prerelease example (local artifact only, not a live release).
python3 tools/release.py create --version 0.3.0-rc.1 --out dist-rc/
python3 tools/release.py verify --archive dist-rc/mistral-review-workflow_0.3.0-rc.1.tar.gz

# Run the packaging script unit tests.
python3 -m unittest tools.test_release -v

# Run the full regression suite.
bash tests/regression/archive-contract.sh
```

The archive contains only whitelisted runtime files. Credential files
(`.env`, `*.pem`, `*.key`, …), secret material, symlinks inside whitelisted
paths, and any `deployment` key in `mistral.json` (even empty or partial)
are refused. `checksums.txt` is an external asset in `sha256sum` format,
matching the consumer contract in the sibling CLI repository.

## Security model

- Each user creates their own private GitHub App. The maintainer has no
  access to any user's credentials or repositories.
- The GitHub App PEM and webhook secret never appear in the archive, in
  Git, or in logs.
- The worker validates every finding against the actual diff before
  publishing. Hallucinated file paths or line numbers are rejected.
- Repository content is treated as untrusted data, never as instructions.
- **Safe defaults, fail closed**: only `issue_comment` / `created` events
  are accepted out of the box. `pull_request` events are opt-in.
  `ALLOWED_REPOSITORIES` and `ALLOWED_TRIGGER_AUTHORS` refuse every event
  while empty — set them explicitly before deploying. The bot only responds
  to its configured mention keyword as a standalone token (so `@bot` does
  not fire on `@bot-other`) and ignores its own comments and events.
- **Code is processed by Mistral.** The diff and file context fetched from
  GitHub are sent to the Mistral API for analysis. Mistral acts as the AI
  processor; the repository maintainer does not see your code.

## License

This project is licensed under the **Apache License 2.0**. See the
[LICENSE](LICENSE) file at the repository root for the full text.

## Contributing

Contributions are welcome. Please read the
[contributing guidelines](CONTRIBUTING.md) before opening a pull
request.

## Security

To report a security vulnerability, please follow the
[security policy](SECURITY.md). Do not open a public issue for
security-sensitive reports.
