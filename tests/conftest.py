from pathlib import Path

import pytest

from terrapilot.audit import AuditLog
from terrapilot.config import Settings
from terrapilot.tools import Toolbox

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings()
    s.workspace_root = tmp_path / "workspaces"
    s.audit_log = tmp_path / "audit.jsonl"
    s.actor = "tester"
    return s


@pytest.fixture
def tools(settings: Settings) -> Toolbox:
    return Toolbox(settings, AuditLog(settings.audit_log, actor="tester"))
