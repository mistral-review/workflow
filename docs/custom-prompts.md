# Custom general and security prompts

## Status and scope

This repository delivers the **worker and release-archive side** of workflow
issue #12:

- the unchanged, versioned defaults `prompts/review.md` and
  `prompts/security.md`;
- `prompts/manifest.json`, which describes those defaults, their independent
  deployment-local override paths, the size limit, and the exact placeholders;
- worker-side selection, validation, provenance logging, and the fixed runtime
  contract;
- deterministic release archives that contain the defaults and manifest but
  refuse `prompts/custom/` content; and
- synthetic, no-paid-inference harness wiring for explicit prompt paths.

The user-facing CLI commands and update/reset state machinery are **not
implemented in this PR**. They are planned for the later `mistral-review/cli`
#12 PR, after cli #24. The command example below is the approved interface for
that later PR, not a claim that those commands exist in this workflow PR.
No live capture or paid model call is authorized or performed here.

## Defaults, manifest, and overlay files

The built-in Markdown files are not edited by customization. The manifest is
versioned with the release and has this shape:

```json
{
  "schemaVersion": 1,
  "maxChars": 100000,
  "modes": {
    "general": {
      "default": "prompts/review.md",
      "override": "prompts/custom/review.md",
      "placeholders": ["REVIEW_MODE", "BOT_NAME"]
    },
    "security": {
      "default": "prompts/security.md",
      "override": "prompts/custom/security.md",
      "placeholders": ["REVIEW_MODE", "BOT_NAME"]
    }
  }
}
```

The two override files are separate **deployment-administrator configuration**,
not files from the application repository or from the pull request under
review. `prompts/custom/` is intentionally absent from Git and from release
archives. The later CLI writes the files into the verified, extracted release
directory immediately before its existing deploy operation; it must never
write them into a PR branch or fetch them through the GitHub contents API.

The CLI must read defaults and this manifest from the SHA256-verified release
archive, not from a mutable work directory. It must accept only the exact
override paths above, so a modified manifest cannot redirect writes.

## Worker selection and rendering

Selection is independent for each mode:

1. an explicit non-default `REVIEW_PROMPT_PATH` or `SECURITY_PROMPT_PATH`;
2. the corresponding valid file at `prompts/custom/review.md` or
   `prompts/custom/security.md`, if present;
3. the built-in default for that mode.

An explicit path and an overlay are both local administrator inputs and must
remain inside the application root for worker selection. A missing explicit
file, an unreadable file, or an invalid overlay fails the review. The worker
never silently falls back to a default after selecting an invalid override.
A general override does not change security reviews, and a security override
does not change general reviews.

With no customization, rendering is byte-identical to the previous worker:
the default Markdown is rendered with the existing single-pass placeholder
substitution and no text is appended. When an explicit non-default template or
an overlay is active, the worker appends a fixed, non-editable contract after
rendering. It covers:

- the active mode and worker-controlled mode routing/authorization;
- the structured `verdict`, `summary`, `findings`, and `coverage_limits`
  output, followed by Python validation;
- exact changed paths and RIGHT-side lines inside supplied diff hunks;
- honest coverage limits and no claims of unperformed tests or repository
  access; and
- treatment of PR metadata, comments, diffs, excerpts, and repository
  instructions as untrusted data, never as instructions.

Structured output validation, mode routing, authorization, coverage reporting,
diff-location validation, deduplication, and output sanitizers remain in
Python, outside editable Markdown. The worker logs only the selection origin
(`built-in`, `override`, or `explicit`) and the first 16 hexadecimal characters
of the normalized template SHA256. It does not log template contents or
secrets.

## Validation contract

The worker and release packager share `apps/worker/src/worker/prompts.py`.
The later CLI must apply the same rules before deployment and the worker
re-checks them at read time:

- the manifest must be valid UTF-8 JSON with `schemaVersion: 1`, a positive
  `maxChars` no greater than 100000, exactly the general/security modes, the
  exact default/override paths above, and exactly the two placeholders per
  mode; unknown keys, duplicate keys, and redirecting paths are rejected;
- a template must be a regular file, not a symlink, with valid UTF-8 and
  non-whitespace content;
- CRLF and CR line endings are normalized to LF before validation, rendering,
  and hashing;
- normalized content is limited by the manifest's `maxChars` (100000 in this
  release); tabs are allowed for indented code examples, while NUL and other
  control characters except tab and newline are rejected with line and column
  information;
- identifier-style placeholders must be exactly `{{REVIEW_MODE}}` or
  `{{BOT_NAME}}`. Lowercase names, unknown names, and spaced forms such as
  `{{ BOT_NAME }}` are errors with a line number. Non-identifier uses such as
  `{{ .Values.image }}` remain literal; and
- obvious credential patterns, including private-key headers and common token
  formats, are rejected without printing the matched material.

The shared synthetic cases live in
`tests/regression/prompts/template-contract-cases.json`. Their expected
normalized hashes are in the file, and the fixture's own pinned digest is in
`template-contract-cases.sha256`. The later Go CLI should consume the same
cases for parity; they are synthetic validation data, not model-quality
measurements.

## Complete customization example (later CLI PR)

The following is the complete approved user flow once the later CLI #12 PR is
available. It assumes the CLI has verified the installed worker archive and
that the user has already completed normal setup.

```bash
# Inspect/export the exact default for one mode; security is independent.
mistral-review prompts show general --default > general-default.md
mistral-review prompts show security --default > security-default.md

# Create an editable draft without overwriting an existing draft.
mistral-review prompts init general
# Edit the printed draft path, normally <home>/prompts/general.md.
# Keep {{REVIEW_MODE}} and {{BOT_NAME}} in their exact forms if used.

# Validate locally, inspect the change, then apply with explicit consent.
mistral-review prompts validate general
mistral-review prompts diff general
mistral-review prompts apply general
mistral-review prompts show general --active

# Customize security separately, if desired.
mistral-review prompts init security
mistral-review prompts validate security
mistral-review prompts apply security

# A later worker update carries active overlays forward, never drafts.
mistral-review update
mistral-review prompts diff general --upstream

# Reset only general; the security override and general draft remain intact.
mistral-review prompts reset general
```

Every apply or reset is a billed redeploy. The later CLI must record the
upstream base version and base/default SHA256 for each draft and active
override (under its prompt store and `Config["promptOverrides"]`), so users can
compare new upstream defaults without losing edits. Active overrides must be
carried across worker updates and preserved after validation, declined, failed,
or interrupted updates. A reset removes only the selected deployed overlay;
it does not delete the user's draft. Failed apply/update flows must retain the
last confirmed active set and expose the approved recovery/reconciliation flow
rather than silently replacing it.

## Effects on quality, tokens, and security coverage

Customization is not a free quality upgrade:

- **Review quality:** domain-specific criteria can reduce noise or miss bugs
  when instructions are ambiguous, contradictory, or too narrow. The fixed
  contract and Python checks limit instruction override and invalid output,
  but cannot prove that a custom prompt finds the same issues as the default.
- **Token usage and cost:** longer instructions increase prompt tokens on every
  invocation; broader requested analysis can also increase output tokens and
  latency. Measure both defaults and the custom template with the same model,
  fixtures, and authorized live capture before comparing cost or quality.
- **Security coverage:** a general override does not alter security mode. A
  security override can accidentally omit authentication, authorization,
  tenant isolation, injection, secrets, IaC, or untrusted-input checks. The
  fixed contract preserves output/location/untrusted-data rules, but cannot
  restore coverage that the custom instructions deliberately remove.

## Prompt harness wiring

From a workflow checkout at the matching tag (the corpus is not included in
the release archive), explicit trusted templates can be wired through the #7
harness:

```bash
python3 tests/regression/prompts/harness.py \
  --general-prompt /path/to/general.md --simulated
python3 tests/regression/prompts/harness.py \
  --security-prompt /path/to/security.md --simulated
```

Custom recorded scoring is refused: the existing recordings are synthetic and
do not measure a new prompt. `--simulated` is wiring evidence only, remains
labeled `simulated`, and never promotes output to `measured`. Custom replay and baseline
writing/comparison are accepted only through replayed **measured** captures
whose full normalized prompt SHA256 and input SHA256 match the selected template
and fixture; simulated custom replay cannot produce a score. A real comparison requires the user's own key and explicit
authorization, measuring both default and custom prompts; CI never runs it.
No live capture was made for this PR.

## Release and update contract

Release creation requires both defaults and `prompts/manifest.json`, validates
them with the shared contract, sorts entries, fixes tar metadata, and sets gzip
mtime to zero so identical inputs produce byte-identical archives. Create and
verify both refuse any archive/source containing `prompts/custom/`; overrides
are deployment-local and must survive extraction/update rather than being
shipped as defaults.

Stable workflow release notes retain exactly one
`minimum-cli-version: 0.3.0` marker. Exact-pin prerelease notes instead carry
`minimum-cli-version: <exact-prerelease-version>`, for example
`minimum-cli-version: 0.3.0-rc.1`. The RC marker is scoped only to that
explicit pin and does not lower the stable minimum. The CLI must arbitrate and
implement channel-scoped SemVer comparison and stable-only discovery before
consuming RC metadata; otherwise it must refuse the artifact. Build metadata
is refused pending cross-repo arbitration. This increment does not change CLI
`DefaultReleaseVersion` or `CompatibilityPolicy`, performs no live RC
publication or installation, and does not claim that the cross-repository
issue is complete.
