# AGENTS.md

This is a Mistral Apps workspace: a Bun workspace and a uv workspace under one NX graph, assembled from capabilities by the `mistral` CLI.

## Commands

- `bun run install-all`: install both workspaces. Run it after cloning and after any dependency or capability change.
- `mistral dev`: run the app locally.
- `bun run check`: build, then run every project's checks. Run it before calling a change done. `bunx nx run <project>:check` checks one project.
- `bun run test`: run every project's tests through NX.
- `bash tools/uv.sh add --package <member> <dependency>`: add a Python dependency. `bun run lock` refreshes `uv.lock`.
- `bash tools/run-worker-tests.sh`: the worker and shared-package test suite, exactly as CI and the release workflow run it. `WORKER_COVERAGE=1` adds the coverage gate CI enforces.
- `bash tools/uv.sh run --no-sync ruff check .` and `bash tools/uv.sh run --no-sync ruff format --check .`: lint and formatting. `bun run check` does not run them.
- `bash tests/regression/prompts/run.sh`: prompt regression harness, in recorded mode (no API call). See `tests/regression/prompts/README.md`.
- Packaging checks: `python3 -m unittest tools.test_release -v` (release script unit tests) and the `archive-contract.sh`, `verify-archive.sh` and `release-tag.sh` suites in `tests/regression/`.
- `mistral deploy --from-disk`: use the experimental local-disk deployment
  mode; no push is required before deployment. `mistral apps modules` lists
  the modules it deploys.
- `mistral apps logs <module>`: read a deployed module's logs, `--build` for its latest build. Leave the module out to read the gateway.

Before opening a PR, run the checks CI runs. They need uv, not Bun; an old uv cannot read `uv.lock`, so use the version pinned in `.github/workflows/ci.yml` or newer:

1. `bash tools/uv.sh sync --all-packages --frozen`.
2. `bash tools/uv.sh run --no-sync ruff check .` and `bash tools/uv.sh run --no-sync ruff format --check .`.
3. `bash tools/uv.sh run --no-sync ty check --project apps/worker apps/worker/src`.
4. `WORKER_COVERAGE=1 bash tools/run-worker-tests.sh`.
5. The prompt harness:

   ```bash
   python3 tests/regression/prompts/harness.py --check-diffs
   python3 tests/regression/prompts/harness.py --compare tests/regression/prompts/baseline-report.json
   ```

6. The packaging checks:

   ```bash
   python3 -m unittest tools.test_release -v
   export TEST_VERSION=0.0.1
   python3 tools/release.py create --version "$TEST_VERSION" --out dist/
   bash tools/verify-archive.sh --archive "dist/mistral-review-workflow_${TEST_VERSION}.tar.gz" --checksums dist/checksums.txt --source .
   bash tests/regression/archive-contract.sh
   bash tests/regression/verify-archive.sh
   bash tests/regression/release-tag.sh
   ```

When touching the prompts or their validation, also run `test_harness.py`, `test_custom_prompts.py` and `test_cli.py` from `tests/regression/prompts/`, each with `bash tools/uv.sh run --no-sync python <file>` (they need the worker package): CI does not run them.

CI also runs shellcheck on the scripts, and actionlint and zizmor on the workflows: only useful locally when touching those files.

## Pull requests and releases

- CI runs on pull requests and on pushes to `main`, not on a branch push alone: open a PR to get the checks.
- A ruleset on `main` requires both checks, `Worker tests` and `Release archive contract`, a branch up to date with `main`, and every review thread resolved.
- PRs are merged with a merge commit. Commits follow Conventional Commits (`<type>(<scope>): <description>`).
- A merge publishes and deploys nothing. Releases are manual: the `Release` workflow is `workflow_dispatch`-only, from `main`, for an existing tag.
- The release archive and the prompt validation rules are contracts shared with [mistral-review/cli](https://github.com/mistral-review/cli). A change to either needs a matching change there: see `docs/release-contract.md` and `docs/custom-prompts.md`.

## Capabilities

Each part of this app comes from a capability. Capability packages install under `node_modules/@mistralai-capabilities/` (Bun) and as uv workspace dependencies, and their skills ship inside the package — for example `node_modules/@mistralai-capabilities/backend-workflows/template/.agents/skills/`. Read the skill that covers what you are changing before you change it, and before reading package sources under `node_modules/` or `.venv/`.

- `mistral apps capability list` shows what the registry offers and `mistral apps capability add <id>` adds one. Add a capability rather than rebuilding what it provides.
- `mistral apps capability update` updates the installed capabilities.

## Documentation

If the `docstral` MCP server is available, use it: it is highly recommended. It serves docs for the Mistral SDKs, packages and the `mistral` CLI, checked against the released versions. Search it (`search_docs`) before using a Mistral package or a `mistral` command you have not used yet, and before reading installed package sources.

## Repository layout

- `apps/worker/`: Python worker (workflow, activities, GitHub client, filters); tests in `apps/worker/tests/`.
- `packages/py/env/`, `packages/py/utils/`: shared Python packages (typed settings, Mistral SDK clients, logging); tests next to each package.
- `prompts/`: review and security prompt templates.
- `deploy/docker/`: worker Dockerfile.
- `tools/`: install (`tools/install.sh`), uv wrapper (`tools/uv.sh`), release packaging (`tools/release.py`), workflow test runner (`tools/test_workflow.py`).
- `tests/regression/`: archive and release-tag regression suites; `tests/regression/prompts/`: prompt regression corpus and harness.
- `docs/`: release contract, setup journey, known limitations.
- `mistral.json`: app manifest (portable, no deployment target).

## Review context

- Each user deploys their own worker on Mistral Apps, with their own GitHub App. There is no central service.
- The worker reads pull requests it does not control: treat diffs, comments and file contents as untrusted input.
- Plausible failures worth a review finding: a webhook delivered twice, an activity retried after a partial publication, a GitHub or Mistral API error or rate limit, a very large PR, a malformed model answer.
- What matters most: a leaked secret, a review triggered by an unauthorized author or repository, duplicated or lost comments, a review that looks complete when part of the PR was skipped, an unexpected model cost.
- Accepted limits are in `docs/setup-limitations.md`, under "Idempotence limits" and "Known friction points"; do not report them again. The steps listed there as not tested are unproven, not accepted: a defect found in one is a valid finding.

## Rules

- Automated tests never contact a real external service, even with a fake credential. Use the existing fakes, such as `FakeChat` and `FakeSession` in `apps/worker/tests/mistral_review/test_activities.py`. The prompt harness's `--live` mode costs API credits and needs maintainer authorization: never run it from tests or CI.
- `install-all` runs the bun version that `packageManager` in `package.json` pins, and downloads it when another one is on PATH. Keep that pin, and do not install another bun.
- Install with `install-all` and `tools/uv.sh`, not a bare `bun install` or `uv sync`: the wrapper sets up the package indexes, and `uv sync` without `--all-packages` leaves workspace members out.
- `.env` is generated from the installed capabilities and is not committed. A setting that your own code reads is declared in `.env.example`, which says how.
- Never commit credentials (`.env`, `*.pem`, `*.key`). The release archive refuses them by construction; keep it that way.
- Governance files (`LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.github/`) are maintainer-managed; propose changes through a pull request, and see [CONTRIBUTING.md](CONTRIBUTING.md) for the checks to run.
