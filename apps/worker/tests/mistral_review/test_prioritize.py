"""Unit tests for the deterministic large-PR prioritization heuristic."""

from worker.workflows.mistral_review.models import ChangedFile, ReviewConfig
from worker.workflows.mistral_review.prioritize import (
    classify_path,
    file_priority_score,
    fit_within_budget,
    parse_patterns,
    prioritize_files,
)


def make_file(path, additions=0, deletions=0, **overrides):
    values = {"path": path, "additions": additions, "deletions": deletions}
    values.update(overrides)
    return ChangedFile(**values)


def test_parse_patterns_splits_strips_and_casefolds():
    assert parse_patterns(" Auth, ,CRYPTO,,payment ") == ("auth", "crypto", "payment")
    assert parse_patterns("") == ()
    assert parse_patterns(" , ,") == ()


def test_classify_path_matches_case_insensitive_substrings():
    config = ReviewConfig()
    assert classify_path("src/auth/login.py", config) == "critical"
    assert classify_path("SRC/AUTH/LOGIN.PY", config) == "critical"
    assert classify_path("src/payments/checkout.py", config) == "critical"
    assert classify_path("src/generated/model.py", config) == "generated"
    assert classify_path("web/node_modules/lib/index.js", config) == "generated"
    assert classify_path("pkg/dist/bundle.js", config) == "generated"
    assert classify_path("src/app.py", config) == "standard"
    assert classify_path("docs/guide.md", config) == "standard"


def test_classify_path_generated_wins_over_critical():
    config = ReviewConfig()
    assert classify_path("vendor/auth/library.py", config) == "generated"


def test_classify_path_honors_configured_patterns():
    config = ReviewConfig(priority_critical_patterns="billing", priority_generated_patterns="")
    assert classify_path("src/billing/invoice.py", config) == "critical"
    assert classify_path("src/auth/login.py", config) == "standard"
    assert classify_path("src/generated/model.py", config) == "standard"


def test_file_priority_score_scales_changed_lines_by_class_weight():
    config = ReviewConfig()
    standard = make_file("src/app.py", additions=30, deletions=2)
    critical = make_file("src/auth/login.py", additions=30, deletions=2)
    generated = make_file("src/generated/model.py", additions=30, deletions=2)

    assert file_priority_score(standard, config) == 32.0
    assert file_priority_score(critical, config) == 320.0
    assert file_priority_score(generated, config) == 6.4


def test_file_priority_score_honors_configured_weights():
    config = ReviewConfig(
        priority_changed_lines_weight=2.0,
        priority_critical_weight=3.0,
        priority_generated_weight=0.5,
    )
    standard = make_file("src/app.py", additions=30, deletions=2)
    critical = make_file("src/auth/login.py", additions=30, deletions=2)
    generated = make_file("src/generated/model.py", additions=30, deletions=2)

    assert file_priority_score(standard, config) == 64.0
    assert file_priority_score(critical, config) == 192.0
    assert file_priority_score(generated, config) == 32.0


def test_file_priority_score_zero_changed_lines_scores_zero():
    config = ReviewConfig()
    assert file_priority_score(make_file("src/auth/login.py"), config) == 0.0


def test_prioritize_files_orders_by_descending_score():
    config = ReviewConfig()
    files = [
        make_file("src/generated/model.py", additions=400),
        make_file("docs/guide.md", additions=5, deletions=1),
        make_file("src/auth/login.py", additions=50, deletions=10),
        make_file("src/app.py", additions=30, deletions=2),
    ]

    ordered = prioritize_files(files, config)

    assert [file.path for file in ordered] == [
        "src/auth/login.py",
        "src/generated/model.py",
        "src/app.py",
        "docs/guide.md",
    ]


def test_prioritize_files_breaks_ties_by_path_and_ignores_input_order():
    config = ReviewConfig()
    files = [
        make_file("src/b.py", additions=10),
        make_file("src/a.py", additions=10),
        make_file("src/c.py", additions=10),
    ]
    expected = ["src/a.py", "src/b.py", "src/c.py"]

    assert [file.path for file in prioritize_files(files, config)] == expected
    assert [file.path for file in prioritize_files(list(reversed(files)), config)] == expected


def test_fit_within_budget_skips_oversized_files_and_continues():
    files = [make_file("big.py"), make_file("small.py"), make_file("tiny.py")]
    sizes = {"big.py": 100, "small.py": 30, "tiny.py": 20}

    included, skipped = fit_within_budget(files, sizes, budget=50)

    assert [file.path for file in included] == ["small.py", "tiny.py"]
    assert [file.path for file in skipped] == ["big.py"]


def test_fit_within_budget_admits_an_exact_fit():
    files = [make_file("a.py"), make_file("b.py")]
    sizes = {"a.py": 50, "b.py": 1}

    included, skipped = fit_within_budget(files, sizes, budget=50)

    assert [file.path for file in included] == ["a.py"]
    assert [file.path for file in skipped] == ["b.py"]


def test_fit_within_budget_with_zero_budget():
    files = [make_file("a.py"), make_file("empty.py")]
    sizes = {"a.py": 1, "empty.py": 0}

    included, skipped = fit_within_budget(files, sizes, budget=0)

    # A zero-size section still fits a zero budget, matching add_section.
    assert [file.path for file in included] == ["empty.py"]
    assert [file.path for file in skipped] == ["a.py"]


def test_fit_within_budget_with_negative_budget_skips_everything():
    files = [make_file("a.py")]

    included, skipped = fit_within_budget(files, {"a.py": 0}, budget=-1)

    assert included == []
    assert [file.path for file in skipped] == ["a.py"]


def test_fit_within_budget_preserves_the_given_order():
    files = [make_file("c.py"), make_file("a.py"), make_file("b.py")]
    sizes = {"a.py": 10, "b.py": 10, "c.py": 10}

    included, skipped = fit_within_budget(files, sizes, budget=25)

    assert [file.path for file in included] == ["c.py", "a.py"]
    assert [file.path for file in skipped] == ["b.py"]
