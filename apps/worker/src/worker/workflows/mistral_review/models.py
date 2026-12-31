from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ReviewMode = Literal["general", "security"]
ReviewPriority = Literal["P0", "P1", "P2", "P3"]
ReviewSeverity = Literal["critical", "high", "medium", "low"]
ReviewReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
ReviewStatus = Literal["starting", "running", "completed", "failed"]

# Default path substrings (case-insensitive) for the large-PR prioritization
# heuristic. Kept in sync with packages/py/env/src/env/review.py; the settings
# alignment test enforces that the two defaults never drift apart.
DEFAULT_PRIORITY_CRITICAL_PATTERNS = "auth,crypto,payment,security,token,secret,permission,password,login"
DEFAULT_PRIORITY_GENERATED_PATTERNS = (
    "generated,vendor,node_modules,dist/,.min.js,package-lock.json,yarn.lock,pnpm-lock.yaml,uv.lock,bun.lock"
)


class ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ReviewConfig(ReviewModel):
    # Safe defaults: only issue_comment "created" events are accepted out of
    # the box. pull_request events are opt-in via TRIGGER_EVENTS. Allowlists
    # fail closed: an empty ALLOWED_REPOSITORIES or ALLOWED_TRIGGER_AUTHORS
    # refuses every event until explicitly configured.
    trigger_events: str = "issue_comment"
    trigger_actions: str = "created"
    allowed_repositories: str = ""
    allowed_trigger_authors: str = ""
    trigger_keyword: str = "@mistral-review"
    mistral_model: str = Field(default="mistral-5-flash", min_length=1, max_length=200)
    mistral_reasoning_effort: ReviewReasoningEffort = "max"
    review_mode: ReviewMode = "general"
    post_inline_comments: bool = True
    post_summary: bool = True
    review_prompt_path: str = Field(default="prompts/review.md", min_length=1, max_length=512)
    security_prompt_path: str = Field(default="prompts/security.md", min_length=1, max_length=512)
    max_changed_files: int = Field(default=300, ge=1, le=300)
    max_context_files: int = Field(default=100, ge=0, le=100)
    max_file_chars: int = Field(default=200_000, ge=1_000, le=200_000)
    max_diff_chars: int = Field(default=1_000_000, ge=4_000, le=1_000_000)
    max_findings: int = Field(default=100, ge=1, le=100)
    # Large-PR first pass: when the diff exceeds max_diff_chars, file sections
    # enter the budget in deterministic priority order (see prioritize.py)
    # instead of GitHub API order. Patterns are CSVs of literal case-insensitive
    # path substrings; weights scale the changed-line count per file class.
    priority_critical_patterns: str = Field(default=DEFAULT_PRIORITY_CRITICAL_PATTERNS, max_length=2_000)
    priority_generated_patterns: str = Field(default=DEFAULT_PRIORITY_GENERATED_PATTERNS, max_length=2_000)
    priority_changed_lines_weight: float = Field(default=1.0, ge=0.0, le=1_000.0)
    priority_critical_weight: float = Field(default=10.0, ge=0.0, le=1_000.0)
    priority_generated_weight: float = Field(default=0.2, ge=0.0, le=1_000.0)
    github_app_id: int | None = Field(default=None, gt=0)
    github_api_base: str = Field(default="https://api.github.com", min_length=1, max_length=2_048)
    github_app_bot_login: str = Field(default="mistral-review[bot]", min_length=1, max_length=200)


class ReviewTarget(ReviewModel):
    delivery_id: str = Field(min_length=1, max_length=128)
    event_name: str = Field(min_length=1, max_length=100)
    action: str = Field(min_length=1, max_length=100)
    installation_id: int = Field(gt=0)
    repository: str = Field(pattern=r"^[^/\s]+/[^/\s]+$", max_length=200)
    pr_number: int = Field(gt=0)
    mode: ReviewMode
    trigger_author: str = Field(default="", max_length=200)
    trigger_comment: str = Field(default="", max_length=20_000)
    trigger_comment_id: int | None = Field(default=None, gt=0)


class ReviewPlan(ReviewModel):
    target: ReviewTarget
    config: ReviewConfig


class ReviewStatusState(ReviewModel):
    head_sha: str = Field(default="", pattern=r"^[0-9a-fA-F]{0,64}$")
    status_comment_id: int | None = Field(default=None, gt=0)


class ReviewStatusInput(ReviewModel):
    plan: ReviewPlan
    status: ReviewStatus
    state: ReviewStatusState | None = None
    error: str = Field(default="", max_length=500)


class ReviewDecision(ReviewModel):
    status: Literal["ignored", "ready"]
    reason: str = Field(default="", max_length=500)
    plan: ReviewPlan | None = None


class LineRange(ReviewModel):
    start: int = Field(ge=1)
    end: int = Field(ge=1)


class ChangedFile(ReviewModel):
    path: str = Field(min_length=1, max_length=4_096)
    status: str = Field(default="modified", max_length=50)
    additions: int = Field(default=0, ge=0)
    deletions: int = Field(default=0, ge=0)
    new_line_ranges: list[LineRange] = Field(default_factory=list, max_length=1_000)
    patch_available: bool = False
    context_included: bool = False
    content_included: bool = False
    skip_reason: str = Field(default="", max_length=500)


class ReviewContext(ReviewModel):
    title: str = Field(default="", max_length=1_000)
    author: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=20_000)
    base_branch: str = Field(default="", max_length=255)
    head_ref: str = Field(default="", max_length=255)
    head_sha: str = Field(min_length=1, max_length=64)
    files: list[ChangedFile] = Field(default_factory=list, max_length=300)
    context_text: str
    coverage_limits: list[str] = Field(default_factory=list, max_length=50)


class ReviewFinding(ReviewModel):
    title: str = Field(min_length=1, max_length=300)
    priority: ReviewPriority
    path: str = Field(min_length=1, max_length=4_096)
    line: int = Field(ge=1)
    explanation: str = Field(min_length=1, max_length=6_000)
    suggestion: str | None = Field(default=None, max_length=2_000)
    severity: ReviewSeverity | None = None
    cwe: str | None = Field(default=None, max_length=80)


class ReviewAnalysis(ReviewModel):
    verdict: Literal["patch_correct", "patch_incorrect", "inconclusive"]
    summary: str = Field(min_length=1, max_length=6_000)
    findings: list[ReviewFinding] = Field(default_factory=list, max_length=100)
    coverage_limits: list[str] = Field(default_factory=list, max_length=50)


class AnalyzeReviewInput(ReviewModel):
    plan: ReviewPlan
    context: ReviewContext


class PublishReviewInput(ReviewModel):
    plan: ReviewPlan
    head_sha: str = Field(min_length=1, max_length=64)
    files: list[ChangedFile] = Field(default_factory=list, max_length=300)
    analysis: ReviewAnalysis


class PublicationResult(ReviewModel):
    inline_created: int = Field(default=0, ge=0)
    inline_existing: int = Field(default=0, ge=0)
    inline_rejected: int = Field(default=0, ge=0)
    summary_status: Literal["not_requested", "created", "updated", "existing", "partial"] = "not_requested"
    summary_parts: int = Field(default=1, ge=1)
    notes: list[str] = Field(default_factory=list, max_length=50)


class ReviewOutcome(ReviewModel):
    status: Literal["ignored", "completed"]
    reason: str = Field(default="", max_length=500)
    delivery_id: str | None = Field(default=None, max_length=128)
    findings: int = Field(default=0, ge=0)
    publication: PublicationResult | None = None
