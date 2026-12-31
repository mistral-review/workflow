# Prompt Regression Corpus

A versioned corpus of diff fixtures and a deterministic evaluation harness for
the review prompts (`prompts/review.md` and `prompts/security.md`). The corpus
measures whether a prompt edit improves relevance (expected findings matched)
or increases noise (false positives) / silence (false negatives).

## Quick start

```bash
# Run the harness (recorded mode -- deterministic, no API cost)
bash tests/regression/prompts/run.sh

# Compare against the committed baseline
bash tests/regression/prompts/run.sh --compare tests/regression/prompts/baseline-report.json

# Regenerate the baseline after an intentional prompt change
bash tests/regression/prompts/run.sh --write-baseline tests/regression/prompts/baseline-report.json
```

## How it works

Each fixture in `fixtures/` describes:

1. **Input**: a set of changed files, each with a diff patch and optional
   full content -- exactly what the worker sends to the model.
2. **Expected findings**: locations (path + line + kind) the model **should**
   flag.
3. **Expected non-findings**: locations the model **must NOT** flag
   (false-positive traps).
4. **Recorded output**: the model's structured response for this input,
   captured with the current prompts. The harness compares this recorded
   output against the expectations -- no API call is made in CI.

The harness computes per-fixture and global metrics:

| Metric | Meaning |
| --- | --- |
| **True positive (TP)** | Expected finding that the model reported |
| **False positive (FP)** | Finding the model reported but was not expected (includes violations of non-findings) |
| **False negative (FN)** | Expected finding the model missed |
| **Precision** | TP / (TP + FP) -- of everything flagged, how much was correct |
| **Recall** | TP / (TP + FN) -- of everything that should be flagged, how much was found |
| **F1** | Harmonic mean of precision and recall |

## Fixture format

Each fixture is a JSON file in `fixtures/`:

```json
{
  "id": "security-sql-injection",
  "description": "Human-readable summary of what this fixture tests",
  "mode": "security",
  "category": "security",
  "input": {
    "files": [
      {
        "path": "src/db/users.py",
        "status": "modified",
        "patch": "@@ -8,7 +8,11 @@ ...",
        "content": "... full file content at head SHA (optional)"
      }
    ]
  },
  "expected": {
    "findings": [
      {
        "path": "src/db/users.py",
        "line": 11,
        "kind": "injection",
        "description": "Why this should be flagged"
      }
    ],
    "non_findings": [
      {
        "path": "src/db/users.py",
        "line": 15,
        "reason": "Why this must NOT be flagged"
      }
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
        "line": 11,
        "explanation": "...",
        "severity": "high",
        "cwe": "CWE-89",
        "suggestion": "..."
      }
    ],
    "coverage_limits": []
  }
}
```

### Field reference

| Field | Required | Description |
| --- | --- | --- |
| `id` | yes | Unique identifier; matches the filename without `.json` |
| `description` | yes | One-line summary of the scenario |
| `mode` | yes | `"general"` (uses `prompts/review.md`) or `"security"` (uses `prompts/security.md`) |
| `category` | yes | `"security"`, `"false-positive"`, or `"general"` -- used for per-category metrics |
| `input.files[].path` | yes | Repository-relative file path |
| `input.files[].status` | no | `"added"`, `"modified"`, `"removed"` (default: `"modified"`) |
| `input.files[].patch` | yes | The unified diff patch for this file |
| `input.files[].content` | no | Full file content at head SHA |
| `expected.findings[].path` | yes | File path where a finding is expected |
| `expected.findings[].line` | yes | RIGHT-side diff line number where the finding is expected |
| `expected.findings[].kind` | yes | Semantic category (e.g. `"injection"`, `"null-dereference"`) |
| `expected.findings[].description` | no | Why this finding matters |
| `expected.non_findings[].path` | yes | File path that must NOT be flagged |
| `expected.non_findings[].line` | yes | Line that must NOT be flagged |
| `expected.non_findings[].reason` | yes | Why flagging this would be a false positive |
| `recorded_output` | yes | The model's structured response (same shape as `ReviewAnalysis`) |

### Matching rules

- A recorded finding **matches** an expected finding when `path` and `line`
  are both equal.
- A recorded finding is a **false positive** when its `path:line` does not
  match any expected finding.
- A recorded finding on a `non_findings` location is a **false positive**
  (tagged as `FORBIDDEN` in the report).
- An expected finding with no matching recorded finding is a **false
  negative**.

## Categories

The initial corpus covers three categories:

### Security (`category: "security"`, `mode: "security"`)

Security-relevant changes that the security prompt must catch:

- `security-sql-injection` -- user input interpolated into SQL
- `security-hardcoded-secret` -- live API key committed to source
- `security-auth-bypass` -- missing authorization check on admin endpoint

### False-positive traps (`category: "false-positive"`)

Changes that look suspicious but must NOT be flagged:

- `fp-intentional-pattern` -- broad exception catch with documented justification
- `fp-test-code` -- test file with mocks and edge-case assertions
- `fp-generated-code` -- auto-generated protobuf file

### General quality (`category: "general"`, `mode: "general"`)

Code-quality findings the general review prompt must catch:

- `general-null-dereference` -- missing null check before property access
- `general-resource-leak` -- file handle leaked on exception
- `general-error-swallowing` -- bare `except: pass` hiding all errors

## Baseline

`baseline-report.json` records the metrics for the current prompts. Any future
change to `prompts/review.md` or `prompts/security.md` must include a
before/after comparison against this baseline in its pull request description:

```bash
# 1. Run with the OLD prompts, save as "before"
git stash && bash tests/regression/prompts/run.sh --json > before.json && git stash pop

# 2. Run with the NEW prompts, save as "after"
bash tests/regression/prompts/run.sh --json > after.json

# 3. Compare against the committed baseline
bash tests/regression/prompts/run.sh --compare tests/regression/prompts/baseline-report.json
```

## Live mode (optional)

The harness supports an optional live mode that sends each fixture to the
Mistral API and compares the live response against expectations:

```bash
MISTRAL_API_KEY=... bash tests/regression/prompts/run.sh --live
```

Live mode is **not** used in CI. It exists for prompt authors who want to
validate a prompt edit against the real model before committing. It costs API
credits and requires `MISTRAL_API_KEY`.

## Adding a fixture

1. Create a new JSON file in `fixtures/` following the format above.
2. Run the harness in recorded mode to verify it loads correctly:
   `bash tests/regression/prompts/run.sh --fixture <your-id>`
3. If the fixture tests a real prompt behavior, capture the actual model
   output (via live mode or manual testing) and paste it as
   `recorded_output`.
4. Regenerate the baseline:
   `bash tests/regression/prompts/run.sh --write-baseline tests/regression/prompts/baseline-report.json`
