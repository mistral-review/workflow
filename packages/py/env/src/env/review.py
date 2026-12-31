from typing import Annotated, Literal

from pydantic import Field

from env._base import BaseEnv
from env._mistral_secrets import WorkspaceSecret


class Env(BaseEnv):
    # Safe defaults: only issue_comment "created" events are accepted out of
    # the box. pull_request events are opt-in via TRIGGER_EVENTS. Allowlists
    # fail closed: an empty ALLOWED_REPOSITORIES or ALLOWED_TRIGGER_AUTHORS
    # refuses every event until explicitly configured.
    trigger_events: str = "issue_comment"
    trigger_actions: str = "created"
    allowed_repositories: str = ""
    allowed_trigger_authors: str = ""
    trigger_keyword: str = "@mistral-review"
    mistral_model: str = "mistral-5-flash"
    mistral_reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"] = "max"
    review_mode: Literal["general", "security"] = "general"
    post_inline_comments: bool = True
    post_summary: bool = True
    review_prompt_path: str = "prompts/review.md"
    security_prompt_path: str = "prompts/security.md"
    max_changed_files: int = 300
    max_context_files: int = 100
    max_file_chars: int = 200_000
    max_diff_chars: int = 1_000_000
    max_findings: int = 100
    # Large-PR first pass: deterministic prioritization when the diff exceeds
    # MAX_DIFF_CHARS. Defaults kept in sync with ReviewConfig in the worker
    # (apps/worker/src/worker/workflows/mistral_review/models.py); the settings
    # alignment test enforces that the two never drift apart.
    priority_critical_patterns: str = "auth,crypto,payment,security,token,secret,permission,password,login"
    priority_generated_patterns: str = (
        "generated,vendor,node_modules,dist/,.min.js,package-lock.json,yarn.lock,pnpm-lock.yaml,uv.lock,bun.lock"
    )
    priority_changed_lines_weight: float = 1.0
    priority_critical_weight: float = 10.0
    priority_generated_weight: float = 0.2
    github_app_id: Annotated[int | None, WorkspaceSecret()] = None
    github_app_private_key: Annotated[str | None, WorkspaceSecret()] = Field(
        default=None,
        repr=False,
    )
    github_app_private_key_path: str | None = None
    github_app_bot_login: str = "mistral-review[bot]"
    github_api_base: str = "https://api.github.com"


# Instantiate Env inside activities. A module-level instance would read dotenv and
# workspace secrets while the determinism sandbox imports workflow modules.
