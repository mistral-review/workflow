# Prompt Regression Corpus

A versioned corpus of diff fixtures and a deterministic evaluation harness for
the review prompts (`prompts/review.md` and `prompts/security.md`).

> **Scoring model (Option B Simplified)**: Scoring is deterministic and
> structural — exact file, RIGHT-side line, maintainer-adjudicated controlled
> kind, and CWE when required. **No lexical/keyword/title/explanation
> heuristics are used.** Titles and explanations remain visible for human
> review but are NOT scored.

> **Provenance warning**: All current fixtures use **synthetic** (authored)
> recordings. Metrics reflect authored expectations, not measured model
> behavior. Real baseline capture via `--live` requires maintainer
> authorization.

## Quick start

```bash
# Run the harness (recorded mode -- deterministic, no API cost)
bash tests/regression/prompts/run.sh

# Validate diff coherence
bash tests/regression/prompts/run.sh --check-diffs

# Run contract tests
python3 tests/regression/prompts/test_harness.py

# Compare against baseline (relative regressions only)
bash tests/regression/prompts/run.sh --compare tests/regression/prompts/baseline-report.json

# Simulated mode with capture (no API cost)
bash tests/regression/prompts/run.sh --simulated --capture-dir /tmp/captures

# Replay saved captures
bash tests/regression/prompts/run.sh --replay-dir /tmp/captures

# Adjudicate pending captures (interactive)
bash tests/regression/prompts/run.sh --adjudicate /tmp/captures
```

## Custom prompt paths

`--general-prompt PATH` and `--security-prompt PATH` select independent trusted
local templates for harness wiring. Custom recorded scoring is refused because
the checked-in recordings are synthetic and say nothing about a new prompt.
`--simulated` is labeled as wiring evidence only and always retains
`simulated` provenance. Custom replay and baseline writing/comparison require
replayed measured captures whose normalized prompt SHA256 and input SHA256 match
the selected template and fixture; simulated custom replay cannot produce a
score, and a changed template hash blocks the comparison.
No live capture is needed or authorized for these contract tests.

The shared valid/invalid validation cases are in
`template-contract-cases.json`; expected normalized template hashes are pinned
in that file and the fixture digest is pinned in
`template-contract-cases.sha256`. Run their CLI contract checks with:

```bash
python3 tests/regression/prompts/test_custom_prompts.py
```

See [docs/custom-prompts.md](../../../docs/custom-prompts.md) for the worker
selection rules and the later CLI flow.

## Scoring contract

### Structural matching (no lexical heuristics)

A recorded finding matches an expected finding when ALL of:

1. **Path**: exact file path match
2. **Line**: exact RIGHT-side diff line match
3. **Controlled kind**: the maintainer-adjudicated `controlled_kind` equals
   the expected `controlled_kind`
4. **CWE**: when the expectation requires a CWE, the recorded finding's CWE
   must match exactly

One-to-one assignment: each recorded finding matches at most one expected
finding. Every extra duplicate is a false positive. Every unmet expectation
is a false negative.

**Titles and explanations are NOT scored.** They remain visible for human
review but have zero effect on metrics. This is verified by contract tests.

### Adjudication workflow

1. **Capture**: A live or simulated run saves a capture file. New captures
   start with `adjudication_status: "pending"`.
2. **Pending**: Pending captures produce **no relevance metric**. They are
   excluded from TP/FP/FN counts and precision/recall/F1.
3. **Adjudicate**: A maintainer runs `--adjudicate DIR` and assigns a
   controlled kind (or "other") to each finding. Adjudication is stored
   separately from the original model response.
4. **Scored**: Adjudicated captures are included in relevance metrics.
5. **Invalidation**: A new capture overwrites the previous one, resetting
   adjudication to pending.

### Controlled kinds

| Kind | Description |
| --- | --- |
| `injection` | SQL/command/code injection |
| `secrets` | Hardcoded credentials or secrets |
| `authorization` | Missing or broken authorization |
| `null-dereference` | Missing null/None check |
| `resource-leak` | Unclosed file/handle/connection |
| `error-swallowing` | Silent exception suppression |
| `other` | No expected diagnosis matches |

## Provenance contract

### Capture provenance (used for scoring)

Reports and replay use the provenance of the **capture actually evaluated**,
never the fixture provenance. Each capture stores:

| Field | Description |
| --- | --- |
| `type` | `synthetic`, `simulated`, or `measured` |
| `captured_at` | UTC ISO 8601 timestamp |
| `requested_model` | Model identifier sent in the API request |
| `returned_model` | Model identifier returned by the API; `null` when the SDK doesn't supply it |
| `prompt_sha256` | **Full** SHA-256 of prompt files used |
| `input_sha256` | SHA-256 of fixture input content (diffs + content) |
| `adjudication_status` | `pending` or `adjudicated` |

### Hash divergence blocking

- **Prompt hash divergence**: blocks replay and comparison. If the prompt
  file changes after capture, the capture is stale.
- **Input hash divergence**: blocks replay. A response cannot be replayed
  against a modified diff.

### Measured-only-from-live

Only the validated `--live` path produces `measured` captures. The
`--simulated` path produces `simulated` captures. There is **no CLI
parameter** that can promote a simulation to measured — the provenance type
is determined by the code path, not by user input.

### Trusted local files

Local manually administered files (fixtures, captures, adjudications,
baselines) are **trusted administrator input**. No cryptographic signature,
remote attestation, or protection against a malicious maintainer is required.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success: all scored fixtures pass, or comparison shows no regressions |
| `1` | Relative regression detected, or scored fixtures have FP/FN |
| `2` | Execution/usage error: pending captures, hash divergence, invalid input, EOF during adjudication, zero scored fixtures, missing files |

**Pending captures** (Blocker 1): produce no relevance metric. Precision/recall/F1 are `None` (not perfect defaults). Zero scored fixtures cannot print PASS. `--write-baseline`, `--compare`, and `--strict` all refuse pending captures with exit 2.

**Hash divergence** (Blocker 2 + replay staleness): recorded mode verifies the fixture's stored prompt hash for the CURRENT mode and the fixture input hash. Missing hash/key fails closed. Prompt or input divergence blocks comparison with exit 2 and recapture guidance. Mode switches (general↔security) are detected because the new mode's prompt file has no recorded hash. **Replay mode** (`--replay-dir`) fails closed on any prompt/input divergence OR missing/empty required hash — exit 2 with recapture/readjudication guidance. This applies to replay-only JSON/text output and to every baseline-writing path: a stale or hash-incomplete capture never prints PASS, produces metrics presented as valid, or creates/overwrites a baseline.

**Adjudication consent** (Blocker 3): `--fixture` filters to only the selected capture. Zero-finding captures require explicit `yes` confirmation. EOF/no input leaves the capture pending and writes nothing (exit 2). Unknown `controlled_kind` values are rejected with a clear error and the capture is unchanged. Unselected capture files remain byte-identical.

## Fixture format

Fixtures are generated by `generate_fixtures.py`:

```json
{
  "id": "security-sql-injection",
  "description": "User lookup refactored from parameterised query to string interpolation",
  "mode": "security",
  "category": "security",
  "provenance": { "type": "synthetic", "...": "..." },
  "input": {
    "files": [
      { "path": "src/db/users.py", "status": "modified", "patch": "@@ ...", "content": "..." }
    ]
  },
  "expected": {
    "findings": [
      {
        "path": "src/db/users.py",
        "line": 5,
        "controlled_kind": "injection",
        "cwe": "CWE-89",
        "description": "User-controlled username is interpolated into SQL"
      }
    ],
    "non_findings": [
      { "path": "src/db/users.py", "line": 12, "reason": "Static query, no user input" }
    ]
  },
  "recorded_output": {
    "verdict": "patch_incorrect",
    "summary": "...",
    "findings": [
      {
        "title": "...",
        "priority": "P1",
        "path": "src/db/users.py",
        "line": 5,
        "explanation": "...",
        "severity": "high",
        "cwe": "CWE-89",
        "adjudication": {
          "status": "adjudicated",
          "controlled_kind": "injection",
          "adjudicated_at": "2026-12-31T00:00:00Z",
          "adjudicated_by": "fixture-author"
        }
      }
    ],
    "coverage_limits": []
  }
}
```

Synthetic fixtures are **born adjudicated** — the `adjudication` block is
assigned at authoring time since there is no live capture to adjudicate.

## CI integration

The harness runs in CI (`.github/workflows/ci.yml`, `python` job):

1. `--check-diffs`: validates diff coherence (blocking)
2. `--compare baseline-report.json`: relative regression check (blocking)

CI uses `--compare` mode so the exit code reflects relative regressions only,
not absolute FP/FN counts.

## Remaining limitations

- **All fixtures are synthetic.** Real baseline capture via `--live` requires
  maintainer authorization (MISTRAL_API_KEY + API cost).
- **Live mode not verified against real API.** Tested via `--simulated` mode
  and capture/replay round-trip only.
- **Full bun checks not run** in the development worktree.
