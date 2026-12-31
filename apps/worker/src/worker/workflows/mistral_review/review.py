import hashlib
import json
import re
from datetime import UTC, datetime

from .filters import bot_name
from .models import (
    ChangedFile,
    LineRange,
    ReviewAnalysis,
    ReviewConfig,
    ReviewFinding,
    ReviewPlan,
    ReviewStatus,
)
from .prioritize import SKIP_REASON_BUDGET, classify_path

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DELIVERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def parse_new_line_ranges(patch: str) -> list[LineRange]:
    ranges: list[LineRange] = []
    for line in patch.splitlines():
        match = _HUNK.match(line)
        if match is None:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        if count > 0:
            ranges.append(LineRange(start=start, end=start + count - 1))
            if len(ranges) >= 1_000:
                break
    return ranges


def finding_location_error(finding: ReviewFinding, files: list[ChangedFile]) -> str | None:
    file = next((item for item in files if item.path == finding.path), None)
    if file is None:
        return "path is not present in the reviewed diff"
    if not file.context_included:
        return "file content was not included in the model context"
    if file.status == "removed":
        return "removed files have no RIGHT diff lines"
    if not any(line_range.start <= finding.line <= line_range.end for line_range in file.new_line_ranges):
        return "line is outside the provided RIGHT diff ranges"
    return None


def validate_analysis(
    analysis: ReviewAnalysis,
    files: list[ChangedFile],
    max_findings: int,
) -> ReviewAnalysis:
    notes = list(analysis.coverage_limits)
    valid: list[ReviewFinding] = []
    seen: set[tuple[str, int, str]] = set()

    for finding in analysis.findings:
        location_error = finding_location_error(finding, files)
        if location_error is not None:
            notes.append(f"Rejected finding at {finding.path}:{finding.line}: {location_error}.")
            continue
        key = (finding.path, finding.line, finding.title.strip().casefold())
        if key in seen:
            continue
        seen.add(key)
        valid.append(finding)

    valid.sort(key=lambda finding: _PRIORITY_ORDER[finding.priority])
    if len(valid) > max_findings:
        notes.append(f"Finding limit reached: kept the first {max_findings} by priority.")
        valid = valid[:max_findings]
    verdict = analysis.verdict
    if verdict != "inconclusive" and not any(
        file.context_included and (file.patch_available or file.content_included) for file in files
    ):
        # Nothing exploitable reached the model: an OK or CHANGES REQUESTED
        # verdict would be published on an empty review, so force inconclusive.
        notes.append(
            "No changed file with reviewable material (diff patch or current content) was included"
            " in the model context; the verdict was forced to inconclusive."
        )
        verdict = "inconclusive"
    return analysis.model_copy(
        update={
            "findings": valid,
            "verdict": verdict,
            "coverage_limits": notes[:50],
        }
    )


def render_prompt(template: str, values: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError(f"unknown prompt placeholder: {name}")
        return values[name]

    return _PLACEHOLDER.sub(replace, template)


def sanitize_text(value: str, max_chars: int, *, escape_html: bool = True) -> str:
    text = _HTML_COMMENT.sub("", value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS.sub("", text)
    text = text.replace("@", "@\u200b")
    if escape_html:
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text[:max_chars]


def _inline_code(value: str, max_chars: int) -> str:
    return " ".join(sanitize_text(value, max_chars).replace("`", "'").split())


def finding_digest(delivery_id: str, finding: ReviewFinding) -> str:
    payload = "\n".join(
        [
            delivery_id,
            finding.path,
            str(finding.line),
            finding.priority,
            finding.title,
            finding.explanation,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def finding_marker(delivery_id: str, finding: ReviewFinding) -> str:
    if not _DELIVERY_ID.fullmatch(delivery_id):
        raise ValueError("invalid delivery id for finding marker")
    marker = {
        "delivery": delivery_id,
        "digest": finding_digest(delivery_id, finding),
    }
    return f"<!-- mistral-review-finding:v1 {json.dumps(marker, separators=(',', ':'))} -->"


def summary_marker(mode: str) -> str:
    if mode not in {"general", "security"}:
        raise ValueError("invalid mode for summary marker")
    marker = {"mode": mode}
    return f"<!-- mistral-review-summary:v1 {json.dumps(marker, separators=(',', ':'))} -->"


_STATUS_META: dict[ReviewStatus, tuple[str, str]] = {
    "starting": ("🚀", "Starting"),
    "running": ("⚙️", "Running"),
    "completed": ("✅", "Completed"),
    "failed": ("❌", "Failed"),
}


def status_marker(delivery_id: str, mode: str) -> str:
    if not _DELIVERY_ID.fullmatch(delivery_id):
        raise ValueError("invalid delivery id for status marker")
    if mode not in {"general", "security"}:
        raise ValueError("invalid mode for status marker")
    marker = {"delivery": delivery_id, "mode": mode}
    return f"<!-- mistral-review-status:v1 {json.dumps(marker, separators=(',', ':'))} -->"


def _review_state_marker(
    plan: ReviewPlan,
    head_sha: str,
    status: ReviewStatus,
) -> str:
    entry = {
        "commit_sha": head_sha or None,
        "has_any_findings": None,
        "has_unresolved_findings": None,
        "status": status,
    }
    empty = {
        "commit_sha": None,
        "has_any_findings": None,
        "has_unresolved_findings": None,
        "status": None,
    }
    state = {
        "code_review": entry if plan.target.mode == "general" else empty,
        "security_review": entry if plan.target.mode == "security" else empty,
    }
    return json.dumps(state, separators=(",", ":"))


def render_status_comment(
    plan: ReviewPlan,
    status: ReviewStatus,
    head_sha: str,
    error: str = "",
    *,
    now: datetime,
) -> str:
    target = plan.target
    emoji, label = _STATUS_META[status]
    if target.mode == "security":
        kind_emoji, kind_label = "🛡️", "Security Review"
    else:
        kind_emoji, kind_label = "📝", "Code Review"
    short_sha = _inline_code(head_sha[:7], 7) or "pending"
    timestamp = now.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    author = " ".join(sanitize_text(target.trigger_author, 200).split())
    trigger = f"Comment by @{author}" if target.event_name == "issue_comment" else f"Pull request by @{author}"
    bot = " ".join(sanitize_text(bot_name(plan.config.github_app_bot_login), 200).split())
    error_text = " ".join(sanitize_text(error, 500).split())
    lines = [
        "<!-- mistral-review-pull-request-review-summary -->",
        status_marker(target.delivery_id, target.mode),
        f"<!-- mistral-review-state:v1 {_review_state_marker(plan, head_sha, status)} -->",
        "",
        "<details>",
        f"<summary><strong>Mistral Review Summary</strong>: {emoji} {label}</summary>",
        "",
        "This comment shows the latest Mistral Review activity on this pull request.",
        "",
        "| Review | Status | Commit | Review trigger |",
        "| --- | --- | --- | --- |",
        f"| {kind_emoji} **{kind_label}** | {emoji} **{label}** "
        f'<relative-time datetime="{timestamp}">{timestamp}</relative-time> '
        f"| `{short_sha}` | {trigger} |",
    ]
    if error_text:
        lines.extend(["", f"**Error**: {error_text}"])
    lines.extend(
        [
            "",
            "<details> <summary>ℹ️ About Mistral Review in GitHub</summary>",
            "<br/>",
            "",
            "Mistral Review reviews pull requests in this repo. Reviews are triggered when you",
            f'- Comment "@{bot}" on a pull request (code review)',
            f'- Comment "@{bot} security" on a pull request (security review).',
            "",
            "Mistral Review updates this comment while a review is running, posts inline",
            "comments if it has suggestions, and posts a summary when the review finishes.",
            "",
            "</details>",
            "",
            "</details>",
        ]
    )
    return "\n".join(lines) + "\n"


def render_finding(finding: ReviewFinding, marker: str) -> str:
    title = " ".join(sanitize_text(finding.title, 300).split())
    explanation = sanitize_text(finding.explanation, 6_000).strip()
    lines = [f"**[{finding.priority}] {title}**", "", explanation]

    metadata = []
    if finding.severity:
        metadata.append(f"Severity: {finding.severity}")
    if finding.cwe:
        metadata.append(f"CWE: {' '.join(sanitize_text(finding.cwe, 80).split())}")
    if metadata:
        lines.extend(["", " | ".join(metadata)])

    if finding.suggestion:
        suggestion = sanitize_text(
            finding.suggestion,
            2_000,
            escape_html=False,
        ).strip()
        if "```" not in suggestion and len(suggestion.splitlines()) <= 3:
            lines.extend(["", "```suggestion", suggestion, "```"])
        else:
            plain = " ".join(sanitize_text(finding.suggestion, 2_000).split())
            lines.extend(["", f"Suggested fix: {plain}"])
    lines.extend(["", marker])
    return "\n".join(lines)


def _priority_class_label(file: ChangedFile, config: ReviewConfig) -> str:
    """Human label for the file's priority class, empty for standard files."""
    priority_class = classify_path(file.path, config)
    if priority_class == "critical":
        return "critical path"
    if priority_class == "generated":
        return "generated/vendored path"
    return ""


def render_file_coverage(files: list[ChangedFile], config: ReviewConfig) -> list[str]:
    """Render the deterministic per-file coverage report for the summary.

    Lists every collected file as reviewed or skipped, with the reason for
    each skip; no file is hidden behind a row cap, so every exclusion stays
    visible. Returns an empty list when every file was reviewed, so summaries
    of fully reviewed pull requests stay unchanged.
    """
    skipped = [file for file in files if not file.context_included]
    if not skipped:
        return []
    reviewed = [file for file in files if file.context_included]
    lines = [_coverage_header(files, config)]
    lines.extend(["", f"**Skipped files ({len(skipped)}):**"])
    for file in skipped:
        reasons = [
            label
            for label in (
                _priority_class_label(file, config),
                file.skip_reason or "not included in the model context",
            )
            if label
        ]
        lines.append(f"- `{_inline_code(file.path, 4_096)}` — {'; '.join(reasons)}")
    if reviewed:
        lines.extend(["", f"**Reviewed files ({len(reviewed)}):**"])
        for file in reviewed:
            labels = [
                label
                for label in (
                    _priority_class_label(file, config),
                    "" if file.content_included else "patch only",
                )
                if label
            ]
            suffix = f" ({'; '.join(labels)})" if labels else ""
            lines.append(f"- `{_inline_code(file.path, 4_096)}`{suffix}")
    return lines


def _verdict_line(
    plan: ReviewPlan,
    head_sha: str,
    analysis: ReviewAnalysis,
    files: list[ChangedFile] | None,
) -> str:
    verdict = {
        "patch_correct": "OK",
        "patch_incorrect": "CHANGES REQUESTED",
        "inconclusive": "INCONCLUSIVE",
    }[analysis.verdict]
    short_sha = _inline_code(head_sha[:10], 10)
    line = f"**Verdict: {verdict}** | **Findings: {len(analysis.findings)}** | **Commit:** `{short_sha}`"
    if files is not None:
        skipped_count = sum(1 for file in files if not file.context_included)
        if skipped_count:
            line += f" | **Coverage: {len(files) - skipped_count}/{len(files)} files reviewed**"
    return line


def _coverage_header(files: list[ChangedFile], config: ReviewConfig) -> str:
    skipped = [file for file in files if not file.context_included]
    reviewed = len(files) - len(skipped)
    header = f"**File coverage: {reviewed} of {len(files)} files reviewed, {len(skipped)} skipped.**"
    if any(file.skip_reason == SKIP_REASON_BUDGET for file in skipped):
        header += (
            f" The diff exceeded the {config.max_diff_chars}-char context budget;"
            " files entered the budget in priority order, highest priority first."
        )
    return header


def render_summary(
    plan: ReviewPlan,
    head_sha: str,
    analysis: ReviewAnalysis,
    notes: list[str],
    *,
    files: list[ChangedFile] | None = None,
) -> str:
    target = plan.target
    label = "Security Review" if target.mode == "security" else "Code Review"
    lines = [
        summary_marker(target.mode),
        "",
        f"### Mistral {label}",
        "",
        _verdict_line(plan, head_sha, analysis, files),
    ]

    coverage_limits = list(analysis.coverage_limits)
    limits = coverage_limits + list(notes)
    if coverage_limits:
        first_limit = " ".join(sanitize_text(coverage_limits[0], 1_000).split())
        lines.extend(
            [
                "",
                f"> **Coverage limited:** {first_limit or 'Review context was truncated.'}",
            ]
        )

    lines.extend(
        [
            "",
            "<details>",
            "<summary>Analysis and coverage details</summary>",
            "",
            sanitize_text(analysis.summary, 6_000).strip(),
        ]
    )

    if analysis.findings:
        lines.extend(["", "#### Findings", ""])
        for finding in analysis.findings:
            title = " ".join(sanitize_text(finding.title, 300).split())
            path = _inline_code(finding.path, 4_096)
            lines.append(f"- [{finding.priority}] `{path}:{finding.line}` {title}")
    else:
        lines.extend(["", "No findings reported."])

    if files is not None:
        coverage_lines = render_file_coverage(files, plan.config)
        if coverage_lines:
            lines.extend(["", "#### File coverage", ""])
            lines.extend(coverage_lines)

    if limits:
        lines.extend(["", "#### Coverage and validation notes", ""])
        lines.extend(f"- {sanitize_text(item, 1_000).strip()}" for item in limits[:50])

    delivery = _inline_code(target.delivery_id, 128)
    repository = _inline_code(target.repository, 200)
    lines.extend(
        [
            "",
            "This review was generated from the diff and file excerpts supplied to the model. "
            "It does not replace running the project tests.",
            "",
            f"Delivery: `{delivery}`. Repository: `{repository}`.",
            "",
            "</details>",
        ]
    )
    return "\n".join(lines)


# --- Comment size enforcement and split publication -------------------------

# GitHub refuses IssueComment bodies beyond 65,536 characters. Every comment
# this worker posts is kept at or below COMMENT_SAFE_BYTES (UTF-8 bytes),
# leaving a safety margin under that limit; an oversized report is split into
# multiple idempotent part comments instead of failing publication.
MAX_COMMENT_BYTES = 65_536
COMMENT_SAFE_BYTES = 64_000

# Hard cap on split parts: the canonical main comment embeds one link per
# secondary part, so the part count must be bounded for the main body to stay
# within COMMENT_SAFE_BYTES. 64 parts x ~63 KB of content each gives ~4 MB of
# report capacity, far beyond any realistic coverage list; exceeding the cap
# stops publication explicitly before any write.
MAX_SUMMARY_PARTS = 64

# Byte reserves for metadata that only exists at publication time: the real
# comment IDs in the canonical main comment's part links, and the conditional
# incomplete-publication notice. Reserving them BEFORE splitting keeps every
# final POST/PATCH body within COMMENT_SAFE_BYTES (a previous flat allowance
# let a 64,000-byte render grow to 64,073 once markers were added).
#
# PART_LINK_PLACEHOLDER marks the link-injection point inside the GENERATED
# split-report envelope only. render_summary_parts splits the generated main
# prefix at this marker into (main_head, main_tail) and publication composes
# main_head + links + main_tail by pure concatenation: rendered PR/analysis
# content is never searched or substituted, so a legitimate path or analysis
# text containing the literal marker is published verbatim.
PART_LINK_PLACEHOLDER = "{{PART_LINKS}}"
_LINK_RESERVE_PER_PART = 96
_LINKS_HEADER_RESERVE = 48
_NOTICE_RESERVE = 384

_SUMMARY_PART_MARKER = re.compile(
    r'<!-- mistral-review-summary-part:v1 \{"mode":"([^"]+)","revision":"([0-9a-f]+)","part":(\d+),"parts":(\d+)\} -->'
)


def summary_part_marker(mode: str, revision: str, part: int, parts: int) -> str:
    """Idempotency marker for one part of a split summary comment.

    Carries the review identity (mode, like the classic summary marker), the
    revision identity (a deterministic content hash), the part index and the
    total part count. Secondary parts are IMMUTABLE: identical content always
    maps to the same revision and the exact same body, so a fresh read can
    reuse the smallest matching comment ID instead of editing anything.
    """
    if mode not in {"general", "security"}:
        raise ValueError("invalid mode for summary part marker")
    if re.fullmatch(r"[0-9a-f]{8,64}", revision) is None:
        raise ValueError("invalid revision for summary part marker")
    if parts < 1 or part < 1 or part > parts:
        raise ValueError("invalid part index for summary part marker")
    marker = {"mode": mode, "revision": revision, "part": part, "parts": parts}
    return f"<!-- mistral-review-summary-part:v1 {json.dumps(marker, separators=(',', ':'))} -->"


def parse_summary_part_marker(body: str, mode: str) -> tuple[str, int] | None:
    """Return the (revision, part index) carried by *body* for *mode*, or None."""
    match = _SUMMARY_PART_MARKER.search(body)
    if match is None or match.group(1) != mode:
        return None
    return match.group(2), int(match.group(3))


_PART_LINK = re.compile(r"^- \[Part (\d+)/(\d+)\]\(#issuecomment-(\d+)\)$", re.MULTILINE)


def render_part_links(selected: dict[int, int], total: int) -> str:
    """Link lines for the canonical main comment: exact IDs of selected parts.

    Readers follow only these links to obtain one complete same-revision
    report; physical duplicate parts may exist but are never referenced.
    """
    return "\n".join(f"- [Part {index}/{total}](#issuecomment-{selected[index]})" for index in sorted(selected))


def parse_part_links(body: str) -> dict[int, int]:
    """Return {part index: comment id} referenced by a main comment body."""
    return {int(match.group(1)): int(match.group(3)) for match in _PART_LINK.finditer(body)}


def render_incomplete_notice(failed_parts: list[int], total: int) -> str:
    """Explicit notice appended to part 1 when some parts failed to publish."""
    shown = failed_parts[:10]
    indices = ", ".join(str(part) for part in shown)
    if len(failed_parts) > len(shown):
        indices += f" and {len(failed_parts) - len(shown)} more"
    return (
        f"> **Incomplete publication:** part(s) {indices} of {total} could not be posted; "
        "this report is incomplete. Retry the review to complete it."
    )


def _split_summary_units(
    plan: ReviewPlan,
    head_sha: str,
    analysis: ReviewAnalysis,
    notes: list[str],
    files: list[ChangedFile] | None,
) -> list[str]:
    """Content units of the summary in publication order, for split mode."""
    target = plan.target
    units: list[str] = [_verdict_line(plan, head_sha, analysis, files)]
    coverage_limits = list(analysis.coverage_limits)
    if coverage_limits:
        first_limit = " ".join(sanitize_text(coverage_limits[0], 1_000).split())
        units.append(f"> **Coverage limited:** {first_limit or 'Review context was truncated.'}")
    if files is not None and any(not file.context_included for file in files):
        # The coverage header sits early so a split report states its coverage
        # on the first part; the per-file bullets follow later.
        units.append(_coverage_header(files, plan.config))
    units.extend(["", "#### Analysis", ""])
    units.append(sanitize_text(analysis.summary, 6_000).strip() or "(empty summary)")
    if analysis.findings:
        units.extend(["", "#### Findings", ""])
        for finding in analysis.findings:
            title = " ".join(sanitize_text(finding.title, 300).split())
            path = _inline_code(finding.path, 4_096)
            units.append(f"- [{finding.priority}] `{path}:{finding.line}` {title}")
    else:
        units.extend(["", "No findings reported."])
    limits = coverage_limits + list(notes)
    if limits:
        units.extend(["", "#### Coverage and validation notes", ""])
        units.extend(f"- {sanitize_text(item, 1_000).strip()}" for item in limits[:50])
    if files is not None:
        coverage_lines = render_file_coverage(files, plan.config)
        if coverage_lines:
            units.extend(["", "#### File coverage (per-file list)"])
            units.extend(coverage_lines[1:])  # the header line was already emitted above
    delivery = _inline_code(target.delivery_id, 128)
    repository = _inline_code(target.repository, 200)
    units.extend(
        [
            "",
            "This review was generated from the diff and file excerpts supplied to the model. "
            "It does not replace running the project tests.",
            "",
            f"Delivery: `{delivery}`. Repository: `{repository}`.",
        ]
    )
    return units


def _pack_summary_units(units: list[str], first_budget: int, other_budget: int) -> list[list[str]]:
    """Greedily pack content units into parts within their UTF-8 byte budgets.

    A unit that alone exceeds its budget is placed on its own part; the hard
    size guard at publication then fails loudly rather than silently
    truncating content.
    """
    parts: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    budget = first_budget
    for unit in units:
        unit_bytes = len(unit.encode("utf-8")) + 1  # joining newline
        if current and current_bytes + unit_bytes > budget:
            parts.append(current)
            current = []
            current_bytes = 0
            budget = other_budget
        current.append(unit)
        current_bytes += unit_bytes
    if current:
        parts.append(current)
    return parts


def _part_heading(mode: str, head_sha: str, index: int, total: int) -> str:
    label = "Security Review" if mode == "security" else "Code Review"
    continued = " (continued)" if index > 1 else ""
    # The commit SHA in every heading keeps each part self-identifying, so a
    # reader can never mistake parts of different revisions for one report.
    short_sha = _inline_code(head_sha[:10], 10)
    return f"### Mistral {label} — part {index}/{total}{continued} (commit `{short_sha}`)"


def _part_pointer(index: int, total: int) -> str:
    if index < total:
        return f"*(Continued in part {index + 1}/{total}.)*"
    return f"*(End of report — {total} parts.)*"


def _secondary_shell(mode: str, revision: str, head_sha: str, index: int, total: int) -> tuple[str, str]:
    """(prefix, suffix) metadata around a secondary part's content units.

    A rendered part is prefix + "\\n" + units + suffix; prefix ends with a
    blank line and suffix starts with one, so exactly one blank line separates
    metadata from content.
    """
    prefix = "\n".join(
        [summary_part_marker(mode, revision, index, total), "", _part_heading(mode, head_sha, index, total), ""]
    )
    suffix = "\n" + _part_pointer(index, total)
    return prefix, suffix


def _main_shell(mode: str, revision: str, head_sha: str, total: int) -> tuple[str, str]:
    """(prefix, suffix) around the canonical main comment's content units.

    The prefix embeds the part-link placeholder exactly once, inside this
    fully generated envelope. render_summary_parts splits the prefix at that
    single generated occurrence into (main_head, main_tail); publication then
    composes main_head + links + main_tail by concatenation, so no rendered
    PR/analysis content is ever searched or substituted.
    """
    prefix = "\n".join(
        [
            summary_marker(mode),
            summary_part_marker(mode, revision, 1, total),
            "",
            _part_heading(mode, head_sha, 1, total),
            "",
            "#### Report parts",
            "",
            PART_LINK_PLACEHOLDER,
            "",
        ]
    )
    suffix = "\n" + _part_pointer(1, total)
    return prefix, suffix


def _shell_len(prefix: str, suffix: str) -> int:
    """Byte length of a part shell with empty content (prefix + newline + suffix)."""
    return len(prefix.encode("utf-8")) + 1 + len(suffix.encode("utf-8"))


def _summary_revision(mode: str, head_sha: str, bodies: list[str]) -> str:
    """Deterministic revision identity: a short hash of mode + SHA + content.

    Same content always yields the same identity (idempotent re-publish);
    any content, SHA or mode change yields a new identity, so each revision's
    immutable parts are distinct and visibly scoped.
    """
    digest = hashlib.sha256("\n".join([mode, head_sha, *bodies]).encode("utf-8")).hexdigest()
    return digest[:16]


def render_summary_parts(
    plan: ReviewPlan,
    head_sha: str,
    analysis: ReviewAnalysis,
    notes: list[str],
    *,
    files: list[ChangedFile] | None = None,
) -> tuple[str, str, list[str], str]:
    """Render the summary for the immutable canonical-report protocol.

    Returns (main_head, main_tail, secondary part bodies, revision identity).
    The canonical main body is composed at publication by pure concatenation:
    main_head + part links + main_tail (links only when secondary parts exist).

    - Single-part reports return (render_summary body, "", [], revision): the
      body is byte-identical to the standard within-budget comment.
    - Split reports split the GENERATED main prefix at its single
      PART_LINK_PLACEHOLDER occurrence into (main_head, main_tail). The split
      happens here, on fully generated envelope text, so publication never
      searches rendered content: a literal marker inside PR-derived paths or
      analysis text is published verbatim, never substituted.

    All final metadata (markers, headings, links reserve, notice reserve) is
    reserved BEFORE splitting, so every final POST/PATCH body stays within
    COMMENT_SAFE_BYTES; shells are measured exactly at worst-case digit widths.
    """
    mode = plan.target.mode
    body = render_summary(plan, head_sha, analysis, notes, files=files)
    if len(body.encode("utf-8")) <= COMMENT_SAFE_BYTES:
        return body, "", [], _summary_revision(mode, head_sha, [body])
    units = _split_summary_units(plan, head_sha, analysis, notes, files)

    # Exact shell measurement at worst-case digit widths (index/total <= 64).
    worst = MAX_SUMMARY_PARTS
    dummy_revision = "0" * 16
    secondary_shell = max(
        _shell_len(*_secondary_shell(mode, dummy_revision, head_sha, worst - 1, worst)),
        _shell_len(*_secondary_shell(mode, dummy_revision, head_sha, worst, worst)),
    )
    main_shell = _shell_len(*_main_shell(mode, dummy_revision, head_sha, worst))
    links_reserve = _LINKS_HEADER_RESERVE + (MAX_SUMMARY_PARTS - 1) * _LINK_RESERVE_PER_PART

    first_budget = COMMENT_SAFE_BYTES - main_shell - links_reserve - _NOTICE_RESERVE
    other_budget = COMMENT_SAFE_BYTES - secondary_shell
    packed = _pack_summary_units(units, first_budget, other_budget)
    revision = _summary_revision(mode, head_sha, ["\n".join(unit_lines) for unit_lines in packed])
    total = len(packed)

    main_prefix, main_suffix = _main_shell(mode, revision, head_sha, total)
    # Structural split of the fully generated prefix at its single placeholder
    # occurrence: unpacking fails loudly if the envelope ever embeds it twice.
    main_head, link_tail = main_prefix.split(PART_LINK_PLACEHOLDER)
    main_tail = link_tail + "\n" + "\n".join(packed[0]) + main_suffix
    secondary = []
    for index, unit_lines in enumerate(packed[1:], start=2):
        prefix, suffix = _secondary_shell(mode, revision, head_sha, index, total)
        secondary.append(prefix + "\n" + "\n".join(unit_lines) + suffix)
    return main_head, main_tail, secondary, revision
