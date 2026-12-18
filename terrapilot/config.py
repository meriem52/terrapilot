"""Runtime settings, read from environment variables with safe defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    modules_dir: Path = ROOT / "modules"
    rules_dir: Path = ROOT / "rules"
    policies_dir: Path = ROOT / "policies"
    workspace_root: Path = field(default_factory=lambda: Path(os.getenv("TERRAPILOT_WORKSPACE", ROOT / "workspaces")))
    audit_log: Path = field(default_factory=lambda: Path(os.getenv("TERRAPILOT_AUDIT_LOG", ROOT / "audit" / "audit.jsonl")))
    provider: str = field(default_factory=lambda: os.getenv("TERRAPILOT_PROVIDER", "anthropic"))
    model: str = field(default_factory=lambda: os.getenv("TERRAPILOT_MODEL", "claude-sonnet-5-5"))
    openai_base_url: str = field(default_factory=lambda: os.getenv("TERRAPILOT_OPENAI_BASE_URL", "http://localhost:8000/v1"))
    max_fix_attempts: int = field(default_factory=lambda: int(os.getenv("TERRAPILOT_MAX_FIX_ATTEMPTS", "3")))
    run_plan: bool = field(default_factory=lambda: os.getenv("TERRAPILOT_RUN_PLAN", "1") == "1")
    actor: str = field(default_factory=lambda: os.getenv("TERRAPILOT_ACTOR", os.getenv("USER", "unknown")))
