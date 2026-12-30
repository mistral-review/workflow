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
- Python `>=3.12,<3.15` and `uv` (the repo wraps it in `tools/uv.sh`).
- The `mistral` CLI only for running or deploying the app locally.

```bash
bun run install-all   # install both the Bun and the uv workspaces
```

## Checks to run before opening a PR

```bash
bun run check          # build, then every project's checks (run this one)
bun run test           # every project's tests through NX
bunx nx run <project>:check   # checks of a single project

# Packaging (release archive contract):
python3 -m unittest tools.test_release -v
bash tests/regression/archive-contract.sh
```

The worker's pytest suite runs through the uv wrapper; the exact invocation
(with the environment variables that isolate it from external services) is
in [.github/workflows/ci.yml](.github/workflows/ci.yml):

```bash
bash tools/uv.sh sync --all-packages --frozen
bash tools/uv.sh run --no-sync pytest -o asyncio_mode=auto \
  apps/worker/tests packages/py/env/tests packages/py/utils/tests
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
