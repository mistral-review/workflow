# AGENTS.md

This is a Mistral Apps workspace: a Bun workspace and a uv workspace under one NX graph, assembled from capabilities by the `mistral` CLI.

## Commands

- `bun run install-all`: install both workspaces. Run it after cloning and after any dependency or capability change.
- `mistral dev`: run the app locally.
- `bun run check`: build, then run every project's checks. Run it before calling a change done. `bunx nx run <project>:check` checks one project.
- `bun run test`: run every project's tests through NX.
- `bash tools/uv.sh add --package <member> <dependency>`: add a Python dependency. `bun run lock` refreshes `uv.lock`.
- Packaging checks: `python3 -m unittest tools.test_release -v` (release script unit tests) and `bash tests/regression/archive-contract.sh` (archive contract regression suite).
- `mistral deploy --from-disk`: use the experimental local-disk deployment
  mode; no push is required before deployment. `mistral apps modules` lists
  the modules it deploys.
- `mistral apps logs <module>`: read a deployed module's logs, `--build` for its latest build. Leave the module out to read the gateway.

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
- `tests/regression/`: archive contract regression suite.
- `docs/`: release contract, setup journey, known limitations.
- `mistral.json`: app manifest (portable, no deployment target).

## Rules

- `install-all` runs the bun version that `packageManager` in `package.json` pins, and downloads it when another one is on PATH. Keep that pin, and do not install another bun.
- Install with `install-all` and `tools/uv.sh`, not a bare `bun install` or `uv sync`: the wrapper sets up the package indexes, and `uv sync` without `--all-packages` leaves workspace members out.
- `.env` is generated from the installed capabilities and is not committed. A setting that your own code reads is declared in `.env.example`, which says how.
- Never commit credentials (`.env`, `*.pem`, `*.key`). The release archive refuses them by construction; keep it that way.
- Governance files (`LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.github/`) are maintainer-managed; propose changes through a pull request, and see [CONTRIBUTING.md](CONTRIBUTING.md) for the checks to run.
