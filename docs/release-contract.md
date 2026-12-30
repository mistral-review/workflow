# Release contract

This document defines the contract between the release archives produced by
`tools/release.py` and the consumer in the sibling CLI repository
(`cli/internal/release/release.go`).

## Release distribution

No release has been published yet. When releases are published, they will
appear on the GitHub repository `mistral-review/workflow` under tags `vX.Y.Z`.

Each release carries two assets:

| Asset | Description |
| --- | --- |
| `mistral-review-workflow_X.Y.Z.tar.gz` | Gzipped tar archive of the workflow runtime |
| `checksums.txt` | SHA256 digest of the archive, in `sha256sum` format |

The first planned version is **0.1.0**. Until a release is published, build
the archive locally:

```bash
python3 tools/release.py create --version 0.1.0 --out dist/
```

## Archive layout

The archive extracts **without a wrapping directory**. All files sit at the
archive root:

```text
mistral.json                  # App manifest (no deployment key)
README.md
AGENTS.md
package.json
pyproject.toml
uv.lock
bun.lock
nx.json
bunfig.toml
.env.example
.gitignore
.gitattributes
.dockerignore
apps/
  worker/
    pyproject.toml
    project.json
    src/worker/...
    tests/...
packages/
  py/
    env/...
    utils/...
prompts/
  review.md
  security.md
deploy/
  docker/
    Dockerfile.worker
    worker-packages/install.sh
tools/
  uv.sh
  install.sh
  lib.sh
  normalise-lockfiles.sh
  release.py
  test_release.py
  test_workflow.py
docs/
  release-contract.md
  setup-journey.md
  setup-limitations.md
```

### Hard rules

1. **`mistral.json` must be at the archive root.** The Mistral CLI reads it
   from the repository root. A wrapping directory breaks `mistral apps deploy`.
2. **`mistral.json` must not contain a `deployment` key.** Each user
   creates their own target on first deploy. Shipping a maintainer's
   `organizationId` or `workspaceId` would direct deployments to the wrong
   Mistral workspace. The packaging script refuses to build an archive whose
   manifest carries a `deployment` key in any form — populated, partial, or
   empty.
3. **`checksums.txt` is an external asset**, not a file inside the archive.
   It contains one line in `sha256sum` format:
   `<sha256-of-archive>  mistral-review-workflow_X.Y.Z.tar.gz` (two spaces
   between digest and filename). The consumer downloads it separately and
   verifies the archive against it before extraction.
4. **Only whitelisted files are archived.** `tools/release.py` builds the
   archive from an explicit whitelist of runtime files and directories.
   Credential files (`.env`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`,
   `id_ed25519`), build artifacts (`__pycache__`, `*.pyc`, `node_modules`,
   `.venv`, `dist`), and VCS directories (`.git`) are excluded. File contents
   are scanned for secret patterns (PEM headers, common token formats).
5. **Symlinks inside whitelisted paths are refused** before any file content
   is read. A symlink could point outside the source tree or to credential
   material; `is_file()` follows it transparently, so the packaging script
   checks `is_symlink()` first and aborts.
6. **Version format is `X.Y.Z`**, validated against `^\d+\.\d+\.\d+$`.

## Packaging script

`tools/release.py` is a Python stdlib-only script (no third-party
dependencies).

### `python3 tools/release.py create`

Builds a release archive from the repository root.

```bash
python3 tools/release.py create --version 0.1.0 --out dist/
# -> dist/mistral-review-workflow_0.1.0.tar.gz
# -> dist/checksums.txt
```

- `--source` (default `.`): source root directory.
- `--out` (default `dist`): output directory.
- `--version` (required): release version in `X.Y.Z` format.

The script refuses to proceed if `mistral.json` is missing, carries a
`deployment` key (in any form), has `kind` other than `"app"`, if any
whitelisted path is a symlink, or if any whitelisted file contains
credential material or secret patterns.

### `python3 tools/release.py verify`

Validates an existing archive against the contract.

```bash
python3 tools/release.py verify --archive dist/mistral-review-workflow_0.1.0.tar.gz
# -> OK: dist/mistral-review-workflow_0.1.0.tar.gz
```

Checks: `mistral.json` at root with `kind: "app"` and no `deployment` key,
no denied files, no path traversal entries, no duplicate entries, no
non-regular entries (symlinks, devices, …), and — when `checksums.txt` sits
next to the archive — that the recorded SHA256 matches.

### Tests

```bash
python3 -m unittest tools.test_release -v     # unit tests (stdlib unittest)
bash tests/regression/archive-contract.sh      # end-to-end regression suite
```

## Environment variable contract

The worker reads its configuration from the following environment variables.
These names are **preserved** from the runtime and must not be renamed:

| Variable | Default | Description |
| --- | --- | --- |
| `TRIGGER_EVENTS` | `issue_comment` | Enabled GitHub events (CSV). `pull_request` is opt-in. |
| `TRIGGER_ACTIONS` | `created` | Enabled GitHub actions (CSV) |
| `ALLOWED_REPOSITORIES` | `(empty = refuse all)` | CSV allowlist of `owner/repo`. **Fails closed when empty.** |
| `ALLOWED_TRIGGER_AUTHORS` | `(empty = refuse all)` | CSV allowlist of GitHub logins. **Fails closed when empty.** |
| `TRIGGER_KEYWORD` | `@mistral-review` | Required mention in issue comments, matched as a standalone token |
| `MISTRAL_MODEL` | `mistral-5-flash` | Model used for analysis |
| `MISTRAL_REASONING_EFFORT` | `max` | Reasoning effort level |
| `REVIEW_MODE` | `general` | `general` or `security` |
| `POST_INLINE_COMMENTS` | `true` | Post inline PR comments |
| `POST_SUMMARY` | `true` | Post summary comment |
| `REVIEW_PROMPT_PATH` | `prompts/review.md` | General review prompt |
| `SECURITY_PROMPT_PATH` | `prompts/security.md` | Security review prompt |
| `MAX_CHANGED_FILES` | `300` | Max files collected from the diff |
| `MAX_CONTEXT_FILES` | `100` | Max files whose content is fetched |
| `MAX_FILE_CHARS` | `200000` | Max chars per file content |
| `MAX_DIFF_CHARS` | `1000000` | Max total context chars |
| `MAX_FINDINGS` | `100` | Max findings published |
| `GITHUB_APP_ID` | (required) | GitHub App numeric ID (workspace secret) |
| `GITHUB_APP_PRIVATE_KEY` | (required) | PEM content (workspace secret) |
| `GITHUB_APP_PRIVATE_KEY_PATH` | `(unset)` | Local PEM file path (alternative) |
| `GITHUB_APP_BOT_LOGIN` | `mistral-review[bot]` | Bot login for mention detection |
| `GITHUB_API_BASE` | `https://api.github.com` | GitHub API base URL |

### Safe defaults

- **Fail closed on allowlists.** `ALLOWED_REPOSITORIES` and
  `ALLOWED_TRIGGER_AUTHORS` default to empty, which refuses every event.
  They must be set explicitly before the worker will process anything.
  The wildcard `*` is accepted as an explicit opt-out.
- **Mentions only by default.** `TRIGGER_EVENTS` defaults to
  `issue_comment` and `TRIGGER_ACTIONS` to `created`. `pull_request` events
  (`opened`, `reopened`, `synchronize`) are opt-in via `TRIGGER_EVENTS`.
- **Keyword required, matched as a standalone token.** `TRIGGER_KEYWORD`
  defaults to `@mistral-review`; a comment that does not contain the keyword
  as a standalone token is ignored. The match uses word-boundary semantics:
  `@bot` does not fire on `@bot-other` or `@bot2`, and `x@bot` does not
  match either. Setting it to `*` disables the keyword filter (explicit
  opt-out).
- **Anti-loop.** Events and comments authored by the GitHub App itself are
  always ignored, regardless of configuration.
- **The webhook secret is never bound to the worker.** It is used only by
  GitHub and the Mistral webhook for signature verification.
