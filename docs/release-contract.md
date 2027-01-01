# Release contract

This document defines the contract between the release archives produced by
`tools/release.py` and the consumer in the sibling CLI repository, the
official CLI [mistral-review/cli](https://github.com/mistral-review/cli)
(`cli/internal/release/release.go`).

## Release distribution

Releases are published on the GitHub repository `mistral-review/workflow`
under tags `v<version>`, on the
[releases page](https://github.com/mistral-review/workflow/releases).

Each release carries two assets:

| Asset | Description |
| --- | --- |
| `mistral-review-workflow_<version>.tar.gz` | Gzipped tar archive of the workflow runtime |
| `checksums.txt` | SHA256 digest of the archive, in `sha256sum` format |

### Stable and exact-pin prerelease versions

Stable versions preserve the existing ASCII `X.Y.Z` acceptance unchanged,
including legacy leading-zero numeric cores. New prerelease versions require a
strict SemVer core and dot-separated prerelease identifiers
(`X.Y.Z-<prerelease>`): their numeric core and numeric prerelease identifiers
refuse leading zeroes, and identifiers must be nonempty ASCII letters, digits,
or hyphens. For example, `0.3.0-rc.1`
uses tag `v0.3.0-rc.1`, asset
`mistral-review-workflow_0.3.0-rc.1.tar.gz`, and that exact asset filename in
`checksums.txt`.

Prereleases are **exact pins only**. Never substitute `latest` or another
version in their tag or asset URLs. Consumer automatic latest/discovery remains
stable-only in the CLI; the workflow also passes `--latest=false` when
publishing a prerelease. Stable build metadata and prerelease build metadata
(`+...`) are refused in this increment because artifact URL encoding and
compatibility-marker precedence for build metadata need cross-repo arbitration.

These examples define the local artifact contract only. No live RC tag,
release, installation, or deployment has been performed or claimed.

Releases are published manually through the **Release** workflow
(`.github/workflows/release.yml`), dispatched from `main` only — see
[Release workflow](#release-workflow). The CLI downloads the assets from
`https://github.com/mistral-review/workflow/releases/download/vX.Y.Z/`, so a
workflow artifact alone is not consumable: the two assets must be attached to
a published GitHub release on the tag.

Consumers download the two assets and verify the SHA256 digest **before
extracting** the archive (replace `X.Y.Z` with the released version):

```bash
curl -fsSL -o mistral-review-workflow_X.Y.Z.tar.gz \
  https://github.com/mistral-review/workflow/releases/download/vX.Y.Z/mistral-review-workflow_X.Y.Z.tar.gz
curl -fsSL -o checksums.txt \
  https://github.com/mistral-review/workflow/releases/download/vX.Y.Z/checksums.txt
shasum -a 256 -c checksums.txt   # must report OK before extracting
tar -xzf mistral-review-workflow_X.Y.Z.tar.gz
```

The official CLI ([github.com/mistral-review/cli](https://github.com/mistral-review/cli))
performs this download and verification automatically. Building the archive
locally from a clone remains available for development — see
[Packaging script](#packaging-script).

## CI versioning

The CI workflow (`.github/workflows/ci.yml`) does **not** freeze a hardcoded
version. On every run (push to `main` or pull request) it generates a unique
test version from the run identifiers:

```text
0.0.<github.run_number>
```

This version is computed once in a dedicated step, exposed as a step output,
and propagated consistently to:

- the `tools/release.py create --version` packaging call;
- the archive filename (`mistral-review-workflow_<version>.tar.gz`);
- the shared archive verification (`tools/verify-archive.sh`): root
  manifest, no wrapping directory, no `deployment` block, no denied files,
  external well-formed `checksums.txt` with the digest actually verified;
- the regression suites, via the `TEST_VERSION` environment variable;
- the uploaded artifact name (`mistral-review-workflow-<version>`), which
  carries exactly the archive and `checksums.txt`.

Because the version changes on every run, a regression that silently falls
back to a frozen `0.1.0` would fail the format and naming checks.

All archive listings are written to a file before any `grep` is applied.
Piping `tar -tzf` into `grep -q` makes GNU tar die on SIGPIPE (exit 2) when
`grep` stops reading early, and `pipefail` turns that into a spurious
failure on Linux.

All GitHub Actions in both workflows are pinned to full-length commit SHAs
(with the version in a comment). The workflows request only `contents: read`
at the top level — fork pull requests receive the same read-only token
automatically — and only the release workflow's isolated `publish` job
elevates to `contents: write` (see below).

## Release workflow

A separate, manually triggered workflow (`.github/workflows/release.yml`)
builds, verifies and **publishes** a GitHub release from a stable or exact-pin
prerelease tag. It runs only on `workflow_dispatch` from `main`; nothing is
published automatically on push or tag creation.

To run it:

1. Create and push the tag on `main`:
   ```bash
   git tag v1.0.0 main
   git push origin v1.0.0
   ```
2. Open the **Actions** tab, select the **Release** workflow, and click
   **Run workflow** with `main` selected as the branch.
3. Enter the version (e.g. `1.0.0`) and type `RELEASE` in the confirmation
   field.

The workflow has two jobs.

**`build` — Release archive build** (`contents: read`):

- refuses to proceed unless the dispatch ref is `refs/heads/main`, the
  confirmation field is exactly `RELEASE`, and the version matches the
  existing `X.Y.Z` grammar or strict SemVer `X.Y.Z-prerelease`; inputs reach
  the shell only through step `env`, never by interpolation into script text.
  The build derives and outputs the version, prerelease flag, and minimum CLI
  version;
- checks out `main` with full history, then runs
  `tools/verify-release-tag.sh`: the tag `v<version>` must exist on `origin`
  and resolve (annotated tags are dereferenced) to a commit that is an
  ancestor of `origin/main`;
- checks out that exact commit SHA with `git checkout --detach` — no branch
  or tag name is resolved, so the checkout cannot be ambiguous;
- runs the packaging unit tests, creates the archive, and verifies it with
  the shared `tools/verify-archive.sh --require-license` (the same checks as
  CI, plus the Apache-2.0 LICENSE gate);
- runs the three regression suites with `TEST_VERSION` set to the release
  version, and the worker tests through the shared
  `tools/run-worker-tests.sh` — the same suites as CI, with no copied steps;
- uploads exactly two files as the workflow artifact:
  `mistral-review-workflow_<version>.tar.gz` and `checksums.txt` (the
  verifier's temporary listings live in a `mktemp` directory, never in
  `dist/`).

**`publish` — Publish GitHub release** (`contents: write`, `needs: build`):

- never checks out the repository and never executes repository code, so the
  write token is never exposed to repository content;
- independently re-validates the dispatch inputs, derives the prerelease flag
  and minimum CLI version again, and checks all of them against the build
  outputs;
- downloads the artifact and requires exactly the two contract assets;
- re-reads the tag through the GitHub API and refuses to publish unless it
  still points at the exact commit SHA the build verified — a tag moved
  between build and publish aborts the run;
- refuses to overwrite: if a release already exists for the tag, the job
  fails;
- really verifies the digest of the downloaded archive
  (`sha256sum -c checksums.txt`) and re-checks that the archive carries an
  Apache-2.0 `LICENSE` at its root — no publication without it;
- creates the release with `gh release create --verify-tag --draft=false`,
  attaching exactly `mistral-review-workflow_<version>.tar.gz` and
  `checksums.txt`, which is what the CLI downloads. Stable releases keep the
  existing automatic-latest default. Prereleases add `--prerelease` and
  `--latest=false`, so their GitHub metadata matches the version suffix and
  they never become automatic latest candidates. Drafts and overwrites remain
  refused.

### Prerelease compatibility metadata

Every release note carries exactly one `minimum-cli-version` marker. Stable
releases retain `minimum-cli-version: 0.3.0`. A prerelease instead carries
`minimum-cli-version: <exact-prerelease-version>`, for example
`minimum-cli-version: 0.3.0-rc.1`. This marker is scoped only to that explicit
prerelease pin; it does not lower or replace the stable channel minimum.

The consuming CLI must arbitrate and implement channel-scoped SemVer
comparison before using this metadata. An exact `0.3.0-rc.1` pin satisfies the
example floor; a newer RC or stable CLI may satisfy it only when the user
explicitly pins that RC worker. Older versions fail closed. Automatic
discovery remains stable-only, and an RC marker never propagates into stable
latest selection. If the CLI treats the marker as a global stable floor or
cannot parse prereleases, it must refuse the RC artifact pending cross-repo
arbitration. Build metadata remains refused until its encoding and precedence
semantics are arbitrated too.

## Archive layout

The archive extracts **without a wrapping directory**. All files sit at the
archive root:

```text
mistral.json                  # App manifest (no deployment key)
README.md
AGENTS.md
LICENSE                       # Apache-2.0 license text
NOTICE                        # Attribution notices (if applicable)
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
  manifest.json               # versioned defaults/override contract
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
  verify-archive.sh           # shared archive contract verification (CI + release)
  verify-release-tag.sh       # shared release-tag verification (release)
  run-worker-tests.sh         # shared worker test entrypoint (CI + release)
docs/
  release-contract.md
  custom-prompts.md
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
6. **Version format preserves existing `X.Y.Z` acceptance and adds strict
   SemVer `X.Y.Z-prerelease`**, using ASCII full-string validation. New
   prerelease cores and numeric prerelease identifiers refuse leading zeroes,
   and empty identifiers are refused. Build metadata (`+...`) is refused
   pending cross-repo arbitration. Prereleases are exact pins only; stable
   behavior is unchanged.
7. **No publication without an Apache-2.0 LICENSE.** When the source tree
   carries a `LICENSE`, it must sit at the archive root and be the Apache-2.0
   text. The release build runs the shared verifier with `--require-license`,
   and the publish job re-checks the downloaded archive before creating the
   release — an archive without an Apache-2.0 `LICENSE` at its root is never
   published.
8. **Prompt defaults are versioned; overlays are deployment-local.** Create
   requires `prompts/review.md`, `prompts/security.md`, and a valid
   `prompts/manifest.json`, and validates them with the shared prompt contract.
   Create and verify refuse every `prompts/custom/` entry: those files are
   administrator overlays, never release content. Entries are sorted and tar
   metadata plus gzip mtime are fixed, so identical inputs produce
   byte-identical archives. See [custom prompts](custom-prompts.md).

## Packaging script

`tools/release.py` is a Python stdlib-only script (no third-party
dependencies).

### `python3 tools/release.py create`

Builds a release archive from the repository root.

```bash
python3 tools/release.py create --version 0.1.0 --out dist/
# -> dist/mistral-review-workflow_0.1.0.tar.gz
# -> dist/checksums.txt

# Exact-pin prerelease example (local artifact only, not a live release).
python3 tools/release.py create --version 0.3.0-rc.1 --out dist-rc/
# -> dist-rc/mistral-review-workflow_0.3.0-rc.1.tar.gz
# -> dist-rc/checksums.txt, naming that exact RC asset
```

- `--source` (default `.`): source root directory.
- `--out` (default `dist`): output directory.
- `--version` (required): stable `X.Y.Z` or exact-pin SemVer
  `X.Y.Z-prerelease`; build metadata is refused.

The script refuses to proceed if `mistral.json` is missing, carries a
`deployment` key (in any form), has `kind` other than `"app"`, if any
whitelisted path is a symlink, if any whitelisted file contains credential
material or secret patterns, if a required default/prompt manifest is missing
or invalid, or if the source contains `prompts/custom/`.

### `python3 tools/release.py verify`

Validates an existing archive against the contract.

```bash
python3 tools/release.py verify --archive dist/mistral-review-workflow_0.1.0.tar.gz
# -> OK: dist/mistral-review-workflow_0.1.0.tar.gz
```

Checks: `mistral.json` at root with `kind: "app"` and no `deployment` key,
the required valid prompt defaults/manifest, no `prompts/custom/` entries, no
denied files, no path traversal entries, no duplicate entries, no non-regular
entries (symlinks, devices, …), and — when `checksums.txt` sits next to the
archive — that the recorded SHA256 matches.

### Shared verification scripts

Three bash entrypoints keep CI and the release workflow identical, so the
checks cannot drift between the two pipelines:

- `tools/verify-archive.sh --archive <archive> [--checksums <file>]
  [--source <dir>] [--require-license]` verifies a built archive against the
  contract: `release.py verify`, root manifest, no wrapping directory, no
  `deployment` block, no denied files, external well-formed `checksums.txt`
  with the digest actually verified (`sha256sum -c`, or `shasum -a 256 -c`
  where coreutils is absent), and the LICENSE rules — when the source tree
  has a `LICENSE` it must sit at the archive root and be the Apache-2.0 text;
  `--require-license` makes an Apache-2.0 LICENSE mandatory (the publication
  gate). Temporary listings and extracts go to a `mktemp` directory, never
  next to the archive, so only the archive and `checksums.txt` remain to
  upload.
- `tools/verify-release-tag.sh <version>`, run from a full-history checkout
  of `main`, checks that `v<version>` exists on `origin` and resolves to a
  commit on `main`'s history, and prints the exact commit SHA on stdout (logs
  go to stderr) so the caller can check out that precise detached commit.
- `tools/run-worker-tests.sh` runs the worker test suite exactly as CI does:
  uv Python setup, frozen workspace sync, then pytest over
  `apps/worker/tests`, `packages/py/env/tests` and `packages/py/utils/tests`
  with the contract environment.

### Tests

```bash
python3 -m unittest tools.test_release -v     # unit tests (stdlib unittest)
bash tests/regression/archive-contract.sh      # end-to-end regression suite
bash tests/regression/verify-archive.sh        # shared verifier scenarios
bash tests/regression/release-tag.sh           # tag verification Git scenarios
TEST_VERSION=2.0.0 bash tests/regression/archive-contract.sh  # specific stable version
TEST_VERSION=0.3.0-rc.1 bash tests/regression/archive-contract.sh  # exact-pin prerelease
```

The regression suite defaults to version `1.2.3` (not `0.1.0`) so it
provably does not depend on a frozen version. CI sets `TEST_VERSION` from
the run identifiers; the release workflow sets it from the tag version. The
unit tests also execute the actual release-workflow validation and creation
blocks with a fake `gh`, covering stable/RC metadata, exact assets, malformed
inputs, and mismatch refusals without any live GitHub mutation.
`tests/regression/verify-archive.sh` builds throwaway source trees and
archives, and `tests/regression/release-tag.sh` builds throwaway remotes and
clones — both under a `mktemp` directory, so the real repository and its refs
are never touched.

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
| `REVIEW_PROMPT_PATH` | `prompts/review.md` | General prompt; explicit non-default path precedes `prompts/custom/review.md`, then the built-in |
| `SECURITY_PROMPT_PATH` | `prompts/security.md` | Security prompt; explicit non-default path precedes `prompts/custom/security.md`, then the built-in |
| `MAX_CHANGED_FILES` | `300` | Max files collected from the diff |
| `MAX_CONTEXT_FILES` | `100` | Max files whose content is fetched |
| `MAX_FILE_CHARS` | `200000` | Max chars per file content |
| `MAX_DIFF_CHARS` | `1000000` | Max total context chars, separators included (the per-review context budget) |
| `MAX_FINDINGS` | `100` | Max findings published |
| `PRIORITY_CRITICAL_PATTERNS` | `auth,crypto,payment,security,token,secret,permission,password,login` | CSV of path substrings marking critical files (large-PR prioritization) |
| `PRIORITY_GENERATED_PATTERNS` | `generated,vendor,node_modules,dist/,.min.js,package-lock.json,yarn.lock,pnpm-lock.yaml,uv.lock,bun.lock` | CSV of path substrings marking generated/vendored files (large-PR prioritization) |
| `PRIORITY_CHANGED_LINES_WEIGHT` | `1.0` | Weight applied to the changed-line count (large-PR prioritization) |
| `PRIORITY_CRITICAL_WEIGHT` | `10.0` | Multiplier applied to critical files (large-PR prioritization) |
| `PRIORITY_GENERATED_WEIGHT` | `0.2` | Multiplier applied to generated/vendored files (large-PR prioritization) |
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

### Large pull requests: prioritized first pass

When a pull request diff exceeds the `MAX_DIFF_CHARS` context budget, the
worker does not truncate silently at the first oversized file. Instead it runs
a deterministic first pass:

- **Budget.** `MAX_DIFF_CHARS` is the per-review context budget, in
  characters, covering the PR metadata headers and every file section
  (diff patch plus fetched content). The `\n\n` separators between context
  parts are charged too, so the produced `context_text` never exceeds the
  budget — verified by an exact-accounting test. It stays configurable
  within its validated range (`4000`–`1000000`).
- **Prioritization.** File sections enter the budget in priority order
  instead of GitHub API order. The score is deterministic and cheap — no
  model call: `score = (additions + deletions) * PRIORITY_CHANGED_LINES_WEIGHT`,
  multiplied by `PRIORITY_CRITICAL_WEIGHT` when the path matches a
  `PRIORITY_CRITICAL_PATTERNS` substring, or by `PRIORITY_GENERATED_WEIGHT`
  when it matches a `PRIORITY_GENERATED_PATTERNS` substring. Patterns are
  literal case-insensitive substrings matched against the file path;
  generated/vendored classification wins when both match. Ties break by path
  ascending, so the order is stable across runs and independent of the API
  order.
- **Greedy fill with patch-only fallback.** Files are tried in priority
  order; each is tried with its full section (patch plus content) and then
  with the diff patch alone, so a file whose content does not fit is still
  reviewed from its patch. A file that fits neither is skipped with the
  reason `over context budget`, and the next file is tried — one oversized
  file cannot block smaller ones.
- **No-material exclusion.** Reviewable material is determined from actual
  content, never key presence: a patch counts only when it carries real
  change lines (`+`/`-`), and content counts only when the decoded text is
  non-whitespace. A file with neither is not rendered and never counted as
  reviewed; it is published with an accurate reason — `no diff patch;
  content is empty`, `no diff patch; content unreadable` (fetch/decode
  failure, invalid Base64, binary) or `no diff patch; content not
  collected` (beyond `MAX_CONTEXT_FILES`). A valid patch keeps a file
  reviewable even when its current content is empty (for example a deleted
  file).
- **Inconclusive when nothing was reviewable.** If no changed file with
  reviewable material (diff patch or current content) reached the model
  context, validation forces the verdict to `inconclusive` with an explicit
  note — an OK verdict is never published on an empty review.
- **Coverage report.** The published summary states the coverage on the
  verdict line (`Coverage: X/Y files reviewed`) and lists **every** collected
  file — skipped files first, each with its reason, then reviewed files
  (with their priority class and a `patch only` mark when the content did
  not fit). Full paths are never truncated, so same-prefix paths stay
  distinguishable, and no row cap hides exclusions. Findings targeting
  skipped files are rejected by location validation, as before.
- **Comment size enforcement and split publication.** Every comment body is
  kept at or below 64,000 UTF-8 bytes — a safety margin under GitHub's
  65,536-character IssueComment limit — with a hard guard at that boundary
  that fails loudly rather than truncating. When the summary exceeds the safe
  budget it is split into deterministically packed part comments; each part
  carries an idempotency marker with the review identity (mode), a revision
  identity, its part index and the total part count
  (`<!-- mistral-review-summary-part:v1 {"mode":...,"revision":...,"part":N,"parts":M} -->`),
  and the canonical main also carries the classic summary marker. Every part
  heading states the commit SHA, so parts of different revisions are visually
  distinguishable. Single-part (within-budget) reports keep the standard
  comment body byte-identical.
- **Immutable canonical-report publication.** Secondary parts are IMMUTABLE:
  each part body deterministically carries the revision identity (a hash of
  mode + commit SHA + report content), its index, the total part count and the
  commit SHA, and is posted at most once — a fresh read reuses the smallest bot
  comment ID whose body exactly matches the expected content, and no part that
  may be referenced is ever edited or deleted. The canonical main comment is
  the smallest bot comment ID carrying the classic marker for the mode; updates
  go ONLY to that ID, written LAST with verdict, coverage, revision and the
  exact IDs/links of the selected parts (`- [Part i/N](#issuecomment-<id>)`),
  so readers follow only the main links to obtain one complete same-revision
  report. Noncanonical mains (from concurrent initial creations) are retained
  untouched as history — never deleted, never updated. Historical parts remain
  visibly revision-scoped via their markers and SHA headings. The main body is
  composed by PURE CONCATENATION around the generated split-report envelope's
  link-injection point (`main_head + links + main_tail`): the render splits the
  fully generated envelope prefix at its single link marker, so publication
  never searches or substitutes rendered content — a legitimate PR path or
  analysis text containing the literal marker (for example
  `src/{{PART_LINKS}}.py`) is published verbatim, in split and non-split
  reports alike.
- **Verification and conflict semantics.** A fresh read before commit verifies
  the existence and exact content of every selected part. A post-commit fresh
  read verifies main and its references: if another complete revision now owns
  main, or any reference is mixed/incomplete, publication fails with an
  explicit retryable `publication_conflict` — never a silent success. Because
  parts are immutable and main is written last with verified links, the visible
  report is always complete for exactly one revision, even when a publisher is
  suspended between its final read and the main PATCH. Duplicate mains from
  concurrent initial creations converge on the canonical smallest ID (including
  a worker crash immediately after POST); duplicate parts may physically remain
  but only the smallest matching ID is ever referenced.
- **Ambiguous-write resolution.** A failed write whose outcome is unknown
  (invalid JSON response, transient HTTP status, timeout/disconnect) is
  resolved by re-reading remote state BEFORE concluding: applied -> continue
  with an explicit note; not confirmed -> explicit retryable conflict;
  read failure or indeterminate state -> preserve everything and propagate an
  explicit error, never a silent success.
- **Retention threshold: predictive preflight reserving new writes (no
  destructive cleanup).** There is no automatic deletion of any comment. The
  limit is a PREDICTIVE preflight, not a transactional reservation: before any
  write belonging to an operation, the worker counts all retained review
  comments (bot-authored issue comments: canonical and history mains,
  immutable parts, status comments) and computes `required_new` — the new issue
  comments that operation requires (missing immutable parts + a possible main
  creation; zero for identical republications and in-place main updates) — and
  refuses when `retained + required_new > MAX_RETAINED_REVIEW_COMMENTS = 2000`.
  The check runs EARLY, before any write of the publish operation (including
  inline findings), so a refused operation leaves no partial inline/status/
  summary writes; the summary render is fixed before the preflight so
  `required_new` is exact (inline outcomes no longer alter the rendered
  report — inline-422 notes remain in `PublicationResult.notes`). It is
  rechecked on a fresh read immediately before the summary writes, and a
  separate preflight gates NEW status-comment creation (updates to an existing
  status comment create nothing and stay allowed). Operations requiring zero
  new comments remain allowed AT the limit (2,000); above it, everything stops
  pending manual cleanup. Concurrent publishers can still exceed the limit
  between the check and the writes — the limit is predictive, not
  transactional. Justification for 2,000: each delivery retains ~1 status
  comment and each distinct revision retains up to `MAX_SUMMARY_PARTS`
  (64) immutable parts plus at most one history main, so 2,000 retained review
  comments represent hundreds of typical revisions while keeping the review
  footprint comfortably below (5x headroom under) the existing 10,000-comment
  pagination ceiling; the 100-page listing cap remains the absolute safety net
  for total comments. At saturation, publication stops explicitly with a
  non-retryable error carrying manual-cleanup guidance, and the existing
  coherent report is preserved. The part count is also capped at
  `MAX_SUMMARY_PARTS = 64` (the canonical main embeds one link per part);
  exceeding it stops publication explicitly before any write.
- **Final byte budgeting.** All final metadata — revision markers, part-link
  reserve, headings, separators, verdict/coverage and the notice reserve — is
  reserved BEFORE splitting, with part shells measured exactly at worst-case
  digit widths. Every final POST/PATCH body is guaranteed <= 64,000 UTF-8 bytes
  with a hard guard at that boundary (a previous flat allowance let a
  64,000-byte render grow to 64,073 once metadata was added).

- **Retryable publication failures propagate.** A retryable GitHub error
  (for example HTTP 503) on any summary part, and any failure of the main
  comment (retryable or not), propagates out of the publish activity so the
  declared activity retry policy (`retry_policy_max_attempts=3`) retries it;
  a workflow whose main report was never published fails instead of
  completing. Only a nonretryable failure of a secondary part (2..N) is
  absorbed: the main comment is then committed with an explicit
  incomplete-publication notice and the result records
  `summary_status="partial"` until a retry completes the report. Full paths
  plus every skip reason remain identifiable across the parts.
- **Within budget, nothing changes for reviewable files.** When the whole
  diff fits, file sections keep their GitHub API order and the context is
  byte-identical to the single-pass behavior (golden-tested); no coverage
  report is rendered when nothing was skipped. The one intentional
  difference: files without reviewable material are excluded as described
  above, in any budget mode.

Multi-pass chained reviews (covering the whole diff across several
executions) are deliberately out of scope for this first pass.
