"""Platform policies, evaluated on the Terraform plan and on the source files.

The same rules exist in Rego (``policies/terraform.rego``) for teams that use Conftest/OPA;
this Python version runs everywhere, with no extra binary, and is what the agent uses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUIRED_TAGS = {"owner", "environment", "cost_center"}
ALLOWED_ENVIRONMENTS = {"dev", "staging", "prod"}
ALLOWED_REGIONS = {"eu-west-3", "eu-west-1"}
DEV_INSTANCE_TYPES = {"t3.micro", "t3.small", "t3.medium"}
INTERNET_OK_PORTS = {80, 443}
MODULE_ONLY_TYPES = {"aws_s3_bucket", "aws_instance", "aws_vpc"}

_SECRET = re.compile(
    r"""(?ix)
    (password|secret|token|api_key|access_key|secret_key|private_key)\s*=\s*"(?!sandbox")[^"$]{6,}"
    |AKIA[0-9A-Z]{16}
    |-----BEGIN [A-Z ]*PRIVATE KEY-----
    """
)


@dataclass
class Finding:
    rule: str
    severity: str  # "error" blocks the change, "approval" needs a human, "warning" is informational
    address: str
    message: str

    def __str__(self) -> str:
        return f"[{self.severity}] {self.rule} {self.address}: {self.message}"


def check_sources(workdir: Path) -> list[Finding]:
    findings: list[Finding] = []
    for tf in sorted(Path(workdir).glob("*.tf")):
        text = tf.read_text(encoding="utf-8")
        for m in _SECRET.finditer(text):
            line = text[: m.start()].count("\n") + 1
            findings.append(Finding("secrets", "error", f"{tf.name}:{line}", "hard-coded secret; use a sensitive variable"))
        for m in re.finditer(r'resource\s+"(\w+)"\s+"(\w+)"', text):
            if m.group(1) in MODULE_ONLY_TYPES:
                findings.append(Finding("use-modules", "error", f"{m.group(1)}.{m.group(2)}",
                                        "create this through the platform module, not a raw resource"))
    return findings


def check_plan(plan: dict[str, Any]) -> list[Finding]:
    findings: list[Finding] = []
    region = _provider_region(plan)
    if region is not None and region not in ALLOWED_REGIONS:
        findings.append(Finding("region", "error", "provider.aws", f"region {region} is not allowed ({', '.join(sorted(ALLOWED_REGIONS))})"))
    if region is None:
        findings.append(Finding("region", "error", "provider.aws", "set the region explicitly in the provider block"))

    for rc in plan.get("resource_changes", []):
        if rc.get("mode") != "managed":
            continue
        address = rc["address"]
        change = rc.get("change", {})
        actions = change.get("actions", [])
        after = change.get("after") or {}

        if "delete" in actions:
            kind = "replaced" if "create" in actions else "deleted"
            findings.append(Finding("destructive-change", "approval", address, f"resource would be {kind}"))

        if rc["type"] in MODULE_ONLY_TYPES and not address.startswith("module."):
            findings.append(Finding("use-modules", "error", address, "create this through the platform module"))

        tags = after.get("tags_all", after.get("tags"))
        if "tags" in after or "tags_all" in after:
            missing = REQUIRED_TAGS - set((tags or {}).keys())
            unknown_tags = (change.get("after_unknown") or {}).get("tags_all") is True
            if missing and not unknown_tags:
                findings.append(Finding("tags", "error", address, f"missing tags: {', '.join(sorted(missing))}"))
            env = (tags or {}).get("environment")
            if env and env not in ALLOWED_ENVIRONMENTS:
                findings.append(Finding("tags", "error", address, f"environment '{env}' is not one of {sorted(ALLOWED_ENVIRONMENTS)}"))

        if rc["type"] == "aws_instance":
            env = (after.get("tags") or {}).get("environment")
            if env == "dev" and after.get("instance_type") not in DEV_INSTANCE_TYPES:
                findings.append(Finding("instance-size", "error", address, f"{after.get('instance_type')} is not allowed in dev"))
            for disk in after.get("root_block_device") or []:
                if disk.get("encrypted") is False:
                    findings.append(Finding("encryption", "error", address, "root disk must be encrypted"))

        if rc["type"] == "aws_security_group":
            for rule in after.get("ingress") or []:
                if "0.0.0.0/0" not in (rule.get("cidr_blocks") or []):
                    continue
                ports = set(range(rule.get("from_port", 0), rule.get("to_port", 0) + 1))
                exposed = ports - INTERNET_OK_PORTS
                if exposed:
                    shown = sorted(exposed)[:5]
                    findings.append(Finding("network-exposure", "error", address, f"ports {shown} open to 0.0.0.0/0"))

        if rc["type"] == "aws_s3_bucket_public_access_block":
            if not all(after.get(k, True) for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")):
                findings.append(Finding("public-storage", "error", address, "public access must stay blocked"))
    return findings


def blocking(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == "error"]


def needs_approval(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == "approval"]


def _provider_region(plan: dict[str, Any]) -> str | None:
    cfg = plan.get("configuration", {}).get("provider_config", {})
    for name, provider in cfg.items():
        if name == "aws" or name.startswith("aws."):
            region = provider.get("expressions", {}).get("region", {})
            if "constant_value" in region:
                return region["constant_value"]
            for ref in region.get("references", []):
                if ref.startswith("var."):
                    var = plan.get("variables", {}).get(ref[4:], {})
                    if "value" in var:
                        return var["value"]
    return None
