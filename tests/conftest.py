import shutil
import uuid
from pathlib import Path

import pytest

from terrapilot.audit import AuditLog
from terrapilot.config import Settings
from terrapilot.tools import Toolbox

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path: Path):
    s = Settings()
    # Workspaces live next to the modules (same drive on Windows, like real use).
    s.workspace_root = REPO / ".test-workspaces" / uuid.uuid4().hex[:8]
    s.audit_log = tmp_path / "audit.jsonl"
    s.actor = "tester"
    yield s
    shutil.rmtree(s.workspace_root, ignore_errors=True)


@pytest.fixture
def tools(settings: Settings) -> Toolbox:
    return Toolbox(settings, AuditLog(settings.audit_log, actor="tester"))
