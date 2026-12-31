"""Deterministic file prioritization for large pull request diffs.

When a pull request diff exceeds the context budget, file sections enter the
budget in priority order instead of GitHub API order, and every skipped file
gets an explicit reason in the published coverage report. The heuristic is
deliberately cheap and deterministic: literal substring matching on the file
path plus the changed-line count, stable tie-breaking by path, and no model
call.
"""

from __future__ import annotations

from .models import ChangedFile, ReviewConfig

# Proximate reason recorded on every file whose section did not fit the
# remaining context budget.
SKIP_REASON_BUDGET = "over context budget"


def parse_patterns(csv: str) -> tuple[str, ...]:
    """Split a CSV of literal path substrings into case-folded needles."""
    return tuple(item.strip().casefold() for item in csv.split(",") if item.strip())


def classify_path(path: str, config: ReviewConfig) -> str:
    """Return "generated", "critical" or "standard" for a file path.

    Matching is case-insensitive literal substring matching on the path.
    Generated/vendored classification wins over critical when both match, so a
    vendored auth library is still deprioritized as vendored code.
    """
    folded = path.casefold()
    if any(needle in folded for needle in parse_patterns(config.priority_generated_patterns)):
        return "generated"
    if any(needle in folded for needle in parse_patterns(config.priority_critical_patterns)):
        return "critical"
    return "standard"


def file_priority_score(file: ChangedFile, config: ReviewConfig) -> float:
    """Deterministic priority score: changed lines scaled by the class weight."""
    score = float(file.additions + file.deletions) * config.priority_changed_lines_weight
    priority_class = classify_path(file.path, config)
    if priority_class == "critical":
        score *= config.priority_critical_weight
    elif priority_class == "generated":
        score *= config.priority_generated_weight
    return score


def prioritize_files(files: list[ChangedFile], config: ReviewConfig) -> list[ChangedFile]:
    """Sort files by descending priority score, ties broken by path ascending.

    The ordering is a total order (paths are unique), so the result is stable
    across runs and independent of the input order.
    """
    return sorted(files, key=lambda file: (-file_priority_score(file, config), file.path))


def fit_within_budget(
    files: list[ChangedFile],
    sizes: dict[str, int],
    budget: int,
) -> tuple[list[ChangedFile], list[ChangedFile]]:
    """Greedily fit file sections into the remaining budget, in the given order.

    A file whose section does not fit is skipped and the next file is tried,
    so one oversized file cannot block smaller ones. Returns (included,
    skipped), each preserving the given order.
    """
    included: list[ChangedFile] = []
    skipped: list[ChangedFile] = []
    remaining = budget
    for file in files:
        size = sizes.get(file.path, 0)
        if size <= remaining:
            remaining -= size
            included.append(file)
        else:
            skipped.append(file)
    return included, skipped
