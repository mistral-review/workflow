import json
import re
from datetime import UTC, datetime

import pytest

from worker.workflows.mistral_review.models import (
    ChangedFile,
    LineRange,
    ReviewAnalysis,
    ReviewConfig,
    ReviewFinding,
    ReviewPlan,
    ReviewTarget,
)
from worker.workflows.mistral_review.review import (
    COMMENT_SAFE_BYTES,
    MAX_SUMMARY_PARTS,
    PART_LINK_PLACEHOLDER,
    finding_location_error,
    finding_marker,
    parse_new_line_ranges,
    parse_part_links,
    parse_summary_part_marker,
    render_file_coverage,
    render_finding,
    render_incomplete_notice,
    render_part_links,
    render_prompt,
    render_status_comment,
    render_summary,
    render_summary_parts,
    sanitize_text,
    status_marker,
    summary_marker,
    summary_part_marker,
    validate_analysis,
)


def changed_file(**overrides):
    values = {
        "path": "src/app.py",
        "new_line_ranges": [LineRange(start=10, end=20)],
        "patch_available": True,
        "context_included": True,
    }
    values.update(overrides)
    return ChangedFile(**values)


def finding(**overrides):
    values = {
        "title": "Handle empty input",
        "priority": "P1",
        "path": "src/app.py",
        "line": 12,
        "explanation": "Empty input raises an exception. Return early instead.",
        "suggestion": "if not value:\n    return",
    }
    values.update(overrides)
    return ReviewFinding(**values)


def analysis(findings):
    return ReviewAnalysis(
        verdict="patch_incorrect",
        summary="The patch needs changes.",
        findings=findings,
    )


STATUS_TIME = datetime(2026, 12, 26, 21, 30, 56, tzinfo=UTC)
STATUS_SHA = "a36b3f6c1354641d9d54a5a534dfa19125dbd2a2"


def status_plan(mode="general", event_name="issue_comment"):
    return ReviewPlan(
        target=ReviewTarget(
            delivery_id="delivery-1",
            event_name=event_name,
            action="created",
            installation_id=456,
            repository="acme/widgets",
            pr_number=42,
            mode=mode,
            trigger_author="alice",
            trigger_comment_id=789 if event_name == "issue_comment" else None,
        ),
        config=ReviewConfig(github_app_id=123),
    )


def test_parse_new_line_ranges():
    patch = "@@ -1,2 +10,3 @@\n a\n+b\n@@ -20,0 +30,0 @@\n@@ -30 +40,2 @@\n"

    ranges = parse_new_line_ranges(patch)

    assert [(item.start, item.end) for item in ranges] == [(10, 12), (40, 41)]


def test_location_must_be_in_included_diff():
    assert finding_location_error(finding(), [changed_file()]) is None
    assert "outside" in finding_location_error(finding(line=99), [changed_file()])
    assert "not present" in finding_location_error(finding(path="other.py"), [changed_file()])
    assert "not included" in finding_location_error(
        finding(),
        [changed_file(context_included=False)],
    )


def test_validate_analysis_rejects_invalid_and_duplicate_findings():
    result = validate_analysis(
        analysis(
            [
                finding(),
                finding(explanation="Same location and title."),
                finding(line=99),
                finding(path="missing.py"),
            ]
        ),
        [changed_file()],
        max_findings=20,
    )

    assert len(result.findings) == 1
    assert len(result.coverage_limits) == 2


def test_validate_analysis_applies_priority_and_limit():
    result = validate_analysis(
        analysis(
            [
                finding(title="Low", priority="P3"),
                finding(title="High", priority="P0", line=13),
            ]
        ),
        [changed_file()],
        max_findings=1,
    )

    assert [item.title for item in result.findings] == ["High"]
    assert any("limit reached" in item for item in result.coverage_limits)


def test_prompt_rendering_is_single_pass_and_rejects_unknown_names():
    assert render_prompt("{{VALUE}}", {"VALUE": "{{OTHER}}"}) == "{{OTHER}}"
    with pytest.raises(ValueError, match="unknown prompt placeholder"):
        render_prompt("{{MISSING}}", {})


def test_sanitize_text_removes_comments_controls_and_mentions():
    result = sanitize_text("hello @user<!-- hidden -->\x00", 100)

    assert "hidden" not in result
    assert "@\u200buser" in result
    assert "\x00" not in result


def test_sanitize_text_escapes_html_but_preserves_code_when_requested():
    assert sanitize_text("<img src=x> & @user", 100) == "&lt;img src=x&gt; &amp; @\u200buser"
    assert sanitize_text("if a < b && b > c:", 100, escape_html=False) == "if a < b && b > c:"


def test_finding_rendering_uses_generated_marker_and_bounded_suggestion():
    item = finding(explanation="Bad @user <!-- injected -->")
    marker = finding_marker("delivery-1", item)

    body = render_finding(item, marker)

    assert marker in body
    assert "```suggestion" in body
    assert "injected" not in body
    assert "@\u200buser" in body


def test_markers_are_stable_for_retry_reconciliation():
    item = finding()

    assert finding_marker("delivery-1", item) == finding_marker("delivery-1", item)
    assert summary_marker("general") == summary_marker("general")
    assert summary_marker("general") != summary_marker("security")
    assert status_marker("delivery-1", "general") == status_marker("delivery-1", "general")
    assert status_marker("delivery-1", "general") != status_marker("delivery-2", "general")


def test_summary_marker_rejects_invalid_mode():
    with pytest.raises(ValueError, match="mode"):
        summary_marker("other")


def test_removed_file_has_no_right_lines():
    error = finding_location_error(finding(), [changed_file(status="removed")])

    assert error is not None
    assert "removed files" in error


def test_hunk_ranges_are_capped():
    patch = "".join(f"@@ -{index} +{index} @@\n" for index in range(1, 1_002))

    assert len(parse_new_line_ranges(patch)) == 1_000


def status_state(body):
    prefix = "<!-- mistral-review-state:v1 "
    return json.loads(body.split(prefix, 1)[1].split(" -->", 1)[0])


def test_status_comment_general_completed():
    body = render_status_comment(
        status_plan(),
        "completed",
        STATUS_SHA,
        now=STATUS_TIME,
    )

    assert "<!-- mistral-review-pull-request-review-summary -->" in body
    assert status_marker("delivery-1", "general") in body
    assert status_state(body) == {
        "code_review": {
            "commit_sha": STATUS_SHA,
            "has_any_findings": None,
            "has_unresolved_findings": None,
            "status": "completed",
        },
        "security_review": {
            "commit_sha": None,
            "has_any_findings": None,
            "has_unresolved_findings": None,
            "status": None,
        },
    }
    assert "<summary><strong>Mistral Review Summary</strong>: ✅ Completed</summary>" in body
    assert "| Review | Status | Commit | Review trigger |" in body
    assert '<relative-time datetime="2026-12-26T21:30:56Z">2026-12-26T21:30:56Z</relative-time>' in body
    assert "`a36b3f6`" in body
    assert "Comment by @alice" in body
    assert "📝 **Code Review**" in body
    assert "**Security Review**" not in body
    assert 'Comment "@mistral-review" on a pull request (code review)' in body
    assert 'Comment "@mistral-review security" on a pull request (security review).' in body


def test_status_comment_security_running():
    body = render_status_comment(
        status_plan(mode="security"),
        "running",
        STATUS_SHA,
        now=STATUS_TIME,
    )

    assert "🛡️ **Security Review**" in body
    assert "**Code Review**" not in body
    assert "⚙️ **Running**" in body
    state = status_state(body)
    assert state["security_review"]["commit_sha"] == STATUS_SHA
    assert state["security_review"]["status"] == "running"
    assert state["code_review"] == {
        "commit_sha": None,
        "has_any_findings": None,
        "has_unresolved_findings": None,
        "status": None,
    }


def test_status_comment_starting_keeps_short_sha():
    body = render_status_comment(
        status_plan(),
        "starting",
        "abc123",
        now=STATUS_TIME,
    )

    assert "🚀 **Starting**" in body
    assert "`abc123`" in body
    assert status_state(body)["code_review"]["status"] == "starting"


def test_status_comment_failed_sanitizes_error_and_marks_pull_request():
    body = render_status_comment(
        status_plan(event_name="pull_request"),
        "failed",
        STATUS_SHA,
        "bad <value> @alice",
        now=STATUS_TIME,
    )

    assert "❌ **Failed**" in body
    assert "**Error**: bad &lt;value&gt; @\u200balice" in body
    assert "Pull request by @alice" in body
    assert status_state(body)["code_review"]["status"] == "failed"


def test_summary_leads_with_verdict_findings_and_commit():
    body = render_summary(status_plan(), STATUS_SHA, analysis([finding()]), [])

    assert body.startswith(summary_marker("general"))
    assert ("**Verdict: CHANGES REQUESTED** | **Findings: 1** | **Commit:** `a36b3f6c13`") in body
    assert body.index("**Verdict:") < body.index("<details>")
    assert "<summary>Analysis and coverage details</summary>" in body
    assert "- [P1] `src/app.py:12` Handle empty input" in body
    assert body.rstrip().endswith("</details>")


def test_summary_ok_flags_coverage_and_sanitizes_details():
    result = ReviewAnalysis(
        verdict="patch_correct",
        summary="The patch looks good.",
        coverage_limits=["Changed-file limit <reached>\ncontinued @alice"],
    )

    body = render_summary(status_plan(), STATUS_SHA, result, ["Validation <note>"])

    assert "**Verdict: OK** | **Findings: 0**" in body
    assert ("> **Coverage limited:** Changed-file limit &lt;reached&gt; continued @\u200balice") in body
    assert body.index("> **Coverage limited:**") < body.index("<details>")
    assert "No major issues found" not in body
    assert "<reached>" not in body
    details = body.split("<details>", 1)[1]
    assert "The patch looks good." in details
    assert "No findings reported." in details
    assert "- Validation &lt;note&gt;" in details


def test_summary_publication_note_is_not_a_coverage_limit():
    result = ReviewAnalysis(
        verdict="patch_correct",
        summary="The patch looks good.",
    )

    body = render_summary(
        status_plan(),
        STATUS_SHA,
        result,
        ["GitHub rejected an inline finding."],
    )

    assert "Coverage limited" not in body
    assert "- GitHub rejected an inline finding." in body


def test_summary_inconclusive_is_not_presented_as_ok():
    result = ReviewAnalysis(
        verdict="inconclusive",
        summary="Context was insufficient.",
    )

    body = render_summary(status_plan(), STATUS_SHA, result, [])

    assert "**Verdict: INCONCLUSIVE** | **Findings: 0**" in body
    assert "**Verdict: OK**" not in body
    assert "No major issues found" not in body


def test_file_coverage_is_empty_when_every_file_was_reviewed():
    config = ReviewConfig()
    files = [changed_file(), changed_file(path="src/other.py")]

    assert render_file_coverage(files, config) == []


def test_file_coverage_lists_skipped_files_with_reasons():
    config = ReviewConfig(max_diff_chars=4_000)
    files = [
        changed_file(path="src/auth/login.py", content_included=True),
        changed_file(path="src/app.py", context_included=False, skip_reason="over context budget"),
        changed_file(path="src/generated/model.py", context_included=False, skip_reason="over context budget"),
    ]

    lines = render_file_coverage(files, config)

    assert lines == [
        "**File coverage: 1 of 3 files reviewed, 2 skipped.** The diff exceeded the 4000-char context"
        " budget; files entered the budget in priority order, highest priority first.",
        "",
        "**Skipped files (2):**",
        "- `src/app.py` — over context budget",
        "- `src/generated/model.py` — generated/vendored path; over context budget",
        "",
        "**Reviewed files (1):**",
        "- `src/auth/login.py` (critical path)",
    ]


def test_file_coverage_without_budget_skips_omits_the_budget_explanation():
    config = ReviewConfig(max_diff_chars=4_000)
    files = [
        changed_file(path="src/app.py", content_included=True),
        changed_file(
            path="assets/logo.png",
            context_included=False,
            skip_reason="no diff patch; content unreadable",
        ),
    ]

    lines = render_file_coverage(files, config)

    assert lines[0] == "**File coverage: 1 of 2 files reviewed, 1 skipped.**"
    assert "- `assets/logo.png` — no diff patch; content unreadable" in lines


def test_file_coverage_falls_back_to_a_generic_reason():
    config = ReviewConfig(max_diff_chars=4_000)
    files = [changed_file(path="src/weird|name.py", context_included=False)]

    lines = render_file_coverage(files, config)

    assert lines[-1] == "- `src/weird|name.py` — not included in the model context"


def test_file_coverage_marks_patch_only_reviewed_files():
    config = ReviewConfig(max_diff_chars=4_000)
    files = [
        changed_file(path="src/app.py", content_included=False),
        changed_file(path="src/other.py", context_included=False, skip_reason="over context budget"),
    ]

    lines = render_file_coverage(files, config)

    assert "- `src/app.py` (patch only)" in lines


def test_file_coverage_lists_every_file_beyond_fifty_without_hiding_exclusions():
    config = ReviewConfig(max_diff_chars=10_000)
    files = [changed_file(path=f"src/file-{index}.py", content_included=True) for index in range(50)]
    # The excluded file is last in list order; it must remain fully visible.
    files.append(changed_file(path="src/big.py", context_included=False, skip_reason="over context budget"))

    lines = render_file_coverage(files, config)

    assert lines[0] == (
        "**File coverage: 50 of 51 files reviewed, 1 skipped.** The diff exceeded the 10000-char context"
        " budget; files entered the budget in priority order, highest priority first."
    )
    assert "- `src/big.py` — over context budget" in lines
    assert not any("not listed" in line for line in lines)
    reviewed_bullets = [line for line in lines if line.startswith("- `src/file-")]
    assert len(reviewed_bullets) == 50


def test_validate_analysis_forces_inconclusive_when_nothing_was_reviewable():
    result = validate_analysis(
        analysis([finding()]),
        [changed_file(context_included=False, skip_reason="over context budget")],
        max_findings=20,
    )

    assert result.verdict == "inconclusive"
    assert any("forced to inconclusive" in note for note in result.coverage_limits)


def test_validate_analysis_keeps_the_verdict_when_a_file_was_reviewed():
    result = validate_analysis(analysis([finding()]), [changed_file()], max_findings=20)

    assert result.verdict == "patch_incorrect"
    assert not any("forced to inconclusive" in note for note in result.coverage_limits)


def test_validate_analysis_keeps_inconclusive_without_adding_a_note():
    result = validate_analysis(
        ReviewAnalysis(verdict="inconclusive", summary="Context was insufficient."),
        [changed_file(context_included=False)],
        max_findings=20,
    )

    assert result.verdict == "inconclusive"
    assert not any("forced to inconclusive" in note for note in result.coverage_limits)


def test_summary_shows_coverage_on_the_verdict_line_only_when_files_were_skipped():
    plan = status_plan()
    reviewed = [changed_file()]
    skipped = [changed_file(context_included=False, skip_reason="over context budget")]
    result = ReviewAnalysis(verdict="patch_correct", summary="The patch looks good.", findings=[])

    full_body = render_summary(plan, STATUS_SHA, result, [], files=reviewed)
    partial_body = render_summary(plan, STATUS_SHA, result, [], files=reviewed + skipped)

    assert "**Coverage:" not in full_body
    assert "#### File coverage" not in full_body
    assert (
        "**Verdict: OK** | **Findings: 0** | **Commit:** `a36b3f6c13` | **Coverage: 1/2 files reviewed**"
        in partial_body
    )
    assert "#### File coverage" in partial_body


def test_summary_part_marker_format_and_validation():
    marker = summary_part_marker("general", "abc123def456", 2, 3)
    assert marker == (
        '<!-- mistral-review-summary-part:v1 {"mode":"general","revision":"abc123def456","part":2,"parts":3} -->'
    )
    assert parse_summary_part_marker(marker, "general") == ("abc123def456", 2)
    assert parse_summary_part_marker(marker, "security") is None
    assert parse_summary_part_marker("no marker here", "general") is None
    with pytest.raises(ValueError, match="mode"):
        summary_part_marker("other", "abc123def456", 1, 1)
    with pytest.raises(ValueError, match="revision"):
        summary_part_marker("general", "not-hex!", 1, 1)
    with pytest.raises(ValueError, match="part"):
        summary_part_marker("general", "abc123def456", 0, 3)
    with pytest.raises(ValueError, match="part"):
        summary_part_marker("general", "abc123def456", 4, 3)


def test_render_summary_parts_passthrough_when_within_budget():
    plan = status_plan()
    result = ReviewAnalysis(verdict="patch_correct", summary="The patch looks good.", findings=[])
    files = [changed_file()]
    main_head, main_tail, secondary, revision = render_summary_parts(plan, STATUS_SHA, result, [], files=files)
    assert main_head + main_tail == render_summary(plan, STATUS_SHA, result, [], files=files)
    assert main_tail == ""
    assert secondary == []
    assert re.fullmatch(r"[0-9a-f]{16}", revision)


def test_render_summary_parts_splits_oversized_report_with_full_paths():
    plan = status_plan()
    files = [
        changed_file(
            path=f"src/{'p' * 190}/file-{index:04d}.py",
            context_included=False,
            skip_reason="over context budget",
        )
        for index in range(300)
    ]
    result = ReviewAnalysis(verdict="patch_correct", summary="Looks good.", findings=[])

    main_head, main_tail, secondary, revision = render_summary_parts(plan, STATUS_SHA, result, [], files=files)

    assert len(secondary) >= 1
    assert re.fullmatch(r"[0-9a-f]{16}", revision)
    # The generated envelope placeholder is split out structurally; no
    # placeholder substitution happens across rendered content.
    assert PART_LINK_PLACEHOLDER not in main_head + main_tail
    total = 1 + len(secondary)
    assert total <= MAX_SUMMARY_PARTS
    # The composed main (worst-case 10-digit comment IDs in every link) and
    # every secondary part stay within the safe byte budget.
    worst_links = render_part_links({index: 10**10 for index in range(2, total + 1)}, total)
    assert len((main_head + worst_links + main_tail).encode("utf-8")) <= COMMENT_SAFE_BYTES
    for body in secondary:
        assert len(body.encode("utf-8")) <= COMMENT_SAFE_BYTES
    for index, body in enumerate(secondary, start=2):
        assert "mistral-review-summary-part:v1" in body
        assert f'"revision":"{revision}"' in body
        assert parse_summary_part_marker(body, "general") == (revision, index)
    # Full paths are never truncated, even beyond the old 200-char cap.
    longest = files[-1].path
    assert len(longest) > 200
    assert any(longest in body for body in [main_head + main_tail, *secondary])
    assert sum("<!-- mistral-review-summary:v1" in body for body in [main_head + main_tail, *secondary]) == 1


def test_render_summary_parts_revision_identity_tracks_content():
    """Same content yields the same revision; any change yields a new one."""
    plan = status_plan()
    files = [
        changed_file(
            path=f"src/{'p' * 190}/file-{index:04d}.py",
            context_included=False,
            skip_reason="over context budget",
        )
        for index in range(300)
    ]
    result = ReviewAnalysis(verdict="patch_correct", summary="Looks good.", findings=[])

    head_a, tail_a, secondary_a, revision_a = render_summary_parts(plan, STATUS_SHA, result, [], files=files)
    head_b, tail_b, secondary_b, revision_b = render_summary_parts(plan, STATUS_SHA, result, [], files=files)
    assert revision_a == revision_b
    assert (head_a, tail_a, secondary_a) == (head_b, tail_b, secondary_b)

    other = ReviewAnalysis(verdict="patch_incorrect", summary="Looks good.", findings=[])
    _, _, _, revision_c = render_summary_parts(plan, STATUS_SHA, other, [], files=files)
    assert revision_c != revision_a

    _, _, _, revision_d = render_summary_parts(plan, "def789", result, [], files=files)
    assert revision_d != revision_a


def test_render_incomplete_notice_lists_failed_parts():
    notice = render_incomplete_notice([2, 5], 7)
    assert "part(s) 2, 5 of 7" in notice
    assert "incomplete" in notice
    long_notice = render_incomplete_notice(list(range(2, 300)), 300)
    assert "and 288 more" in long_notice


def test_part_links_render_and_parse_roundtrip():
    selected = {2: 101, 3: 102}
    rendered = render_part_links(selected, 3)
    assert rendered == "- [Part 2/3](#issuecomment-101)\n- [Part 3/3](#issuecomment-102)"
    assert parse_part_links(rendered) == selected
    assert parse_part_links("no links here") == {}
    assert render_part_links({}, 3) == ""


def test_part_links_compose_structurally_into_main_envelope():
    plan = status_plan()
    files = [
        changed_file(
            path=f"src/{'p' * 190}/file-{index:04d}.py",
            context_included=False,
            skip_reason="over context budget",
        )
        for index in range(300)
    ]
    result = ReviewAnalysis(verdict="patch_correct", summary="Looks good.", findings=[])
    main_head, main_tail, secondary, revision = render_summary_parts(plan, STATUS_SHA, result, [], files=files)
    links = render_part_links({2: 555}, 1 + len(secondary))
    # Publication composes by pure concatenation around the generated
    # envelope's link-injection point — no placeholder substitution.
    final = main_head + links + main_tail
    assert parse_part_links(final) == {2: 555}
    assert len(final.encode("utf-8")) <= COMMENT_SAFE_BYTES


def test_part_links_placeholder_in_pr_content_is_published_verbatim():
    """A literal {{PART_LINKS}} in PR-derived content is never substituted.

    Regression: a legitimate excluded path named src/{{PART_LINKS}}.py was
    published as src/.py because publication globally replaced the placeholder
    across rendered content (including non-split summaries).
    """
    plan = status_plan()
    marker_path = f"src/{PART_LINK_PLACEHOLDER}.py"
    result = ReviewAnalysis(
        verdict="patch_correct",
        summary=f"See {PART_LINK_PLACEHOLDER} for details.",
        findings=[],
    )

    # Non-split: the standard body must stay byte-identical, marker included.
    files = [changed_file(path=marker_path, context_included=False, skip_reason="over context budget")]
    main_head, main_tail, secondary, _ = render_summary_parts(plan, STATUS_SHA, result, [], files=files)
    assert secondary == []
    body = main_head + main_tail
    assert body == render_summary(plan, STATUS_SHA, result, [], files=files)
    assert marker_path in body
    assert f"See {PART_LINK_PLACEHOLDER} for details." in body

    # Split: the marker occurrences originating in PR content survive
    # verbatim; only the generated envelope point receives the links.
    files = [
        changed_file(
            path=f"src/{'p' * 190}/file-{index:04d}.py",
            context_included=False,
            skip_reason="over context budget",
        )
        for index in range(300)
    ] + [changed_file(path=marker_path, context_included=False, skip_reason="over context budget")]
    main_head, main_tail, secondary, _ = render_summary_parts(plan, STATUS_SHA, result, [], files=files)
    assert secondary, "expected a split report"
    links = render_part_links({index: 1000 + index for index in range(2, 2 + len(secondary))}, 1 + len(secondary))
    final = main_head + links + main_tail
    assert marker_path in final or any(marker_path in part for part in secondary)
    assert f"See {PART_LINK_PLACEHOLDER} for details." in final or any(
        f"See {PART_LINK_PLACEHOLDER} for details." in part for part in secondary
    )
    # Links were injected exactly once, at the generated envelope point.
    assert parse_part_links(final) == {index: 1000 + index for index in range(2, 2 + len(secondary))}
    assert final.count("- [Part ") == len(secondary)
