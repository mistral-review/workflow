# Contributing

Thanks for your interest in contributing to Mistral Review Workflow.

## Workflow

1. Fork the repository and create a branch from `main`.
2. Make your change. Keep it focused: one concern per pull request.
3. Run the checks below and make sure they pass.
4. Open a pull request from your fork against `main`.

By contributing, you agree that your contributions are distributed under
the project's [Apache-2.0 license](LICENSE).

## Development setup

Prerequisites:

- Bun — the version pinned by `packageManager` in `package.json`;
  `install-all` downloads it when another one is on PATH.
- Python `>=3.12,<3.15` and `uv` (the repo wraps it in `tools/uv.sh`). An old
  uv cannot read `uv.lock`: use the version pinned in
  [.github/workflows/ci.yml](.github/workflows/ci.yml) or newer.
- The `mistral` CLI only for running or deploying the app locally.

```bash
bun run install-all   # install both the Bun and the uv workspaces
```

## Checks to run before opening a PR

CI runs the checks below. They need uv, not Bun:

```bash
bash tools/uv.sh sync --all-packages --frozen

# Lint, formatting and types
bash tools/uv.sh run --no-sync ruff check .
bash tools/uv.sh run --no-sync ruff format --check .
bash tools/uv.sh run --no-sync ty check --project apps/worker apps/worker/src

# Worker and shared-package tests, isolated from external services,
# with the coverage gate
WORKER_COVERAGE=1 bash tools/run-worker-tests.sh

# Prompt regression harness (recorded mode, no API call)
python3 tests/regression/prompts/harness.py --check-diffs
python3 tests/regression/prompts/harness.py --compare tests/regression/prompts/baseline-report.json

# Packaging (release archive contract)
python3 -m unittest tools.test_release -v
bash tests/regression/archive-contract.sh
bash tests/regression/verify-archive.sh
bash tests/regression/release-tag.sh
```

CI also verifies a freshly built archive, and lints the shell scripts and
workflow files. [AGENTS.md](AGENTS.md) has the archive commands and the extra
tests to run when you change the prompts.

With Bun installed, the NX targets cover part of the same checks (not ruff,
the coverage gate, the prompt harness or packaging):

```bash
bun run check          # build, then every project's checks
bun run test           # every project's tests through NX
bunx nx run <project>:check   # checks of a single project
```

Python dependencies go through the wrapper, never a bare `uv add`:

```bash
bash tools/uv.sh add --package <member> <dependency>
bun run lock           # refresh uv.lock
```

## Commit messages

Follow Conventional Commits: `<type>(<scope>): <description>` with a type
such as `feat`, `fix`, `refactor`, `docs`, `test`, or `chore`.

## Secrets and credentials

- Never commit secrets. `.env` is generated locally from the installed
  capabilities and is gitignored; declare any new setting your code reads
  in [.env.example](.env.example), which documents how.
- Credential files (`.env`, `*.pem`, `*.key`, ...) are refused by the
  release archive by construction — keep it that way and never weaken the
  denylist in `tools/release.py`.
- Use test accounts and placeholder values in tests, logs, issues, and PRs.

## Code of conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
