"""Human approval gate.

An approval is bound to the exact plan a person read: its SHA-256 digest. If the plan changes
after approval (new generation, someone edits a file), the approval no longer matches and
``apply`` refuses to run.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .audit import AuditLog


class ApprovalError(RuntimeError):
    pass


@dataclass(frozen=True)
class Approval:
    workspace: str
    plan_digest: str
    approver: str


def plan_digest(workspace: Path) -> str:
    plan_file = Path(workspace) / "tfplan"
    if not plan_file.exists():
        raise ApprovalError("no saved plan in this workspace: run the checks first")
    return hashlib.sha256(plan_file.read_bytes()).hexdigest()


class ApprovalGate:
    def __init__(self, audit: AuditLog) -> None:
        self.audit = audit

    def challenge(self, workspace: Path) -> str:
        """Short code the approver must type back, proving they saw this exact plan."""
        return plan_digest(workspace)[:8]

    def approve(self, workspace: Path, approver: str, typed_code: str) -> Approval:
        digest = plan_digest(workspace)
        if typed_code.strip() != digest[:8]:
            self.audit.record("approval_rejected", workspace=str(workspace), reason="code mismatch", approver=approver)
            raise ApprovalError("the code does not match the current plan")
        self.audit.record("approval_granted", workspace=str(workspace), plan_digest=digest, approver=approver)
        return Approval(str(workspace), digest, approver)

    def verify(self, workspace: Path, approval: Approval | None) -> None:
        if approval is None:
            raise ApprovalError("apply needs a human approval")
        if approval.workspace != str(workspace) or approval.plan_digest != plan_digest(workspace):
            raise ApprovalError("the plan changed since it was approved: review it again")
