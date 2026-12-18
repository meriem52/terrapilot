from terrapilot import policy

TAGS = {"owner": "team-a", "environment": "dev", "cost_center": "cc-1"}


def plan(*changes, region="eu-west-3"):
    return {
        "configuration": {"provider_config": {"aws": {"expressions": {"region": {"constant_value": region}}}}},
        "resource_changes": list(changes),
    }


def rc(address, type_, after, actions=("create",)):
    return {"address": address, "type": type_, "mode": "managed", "change": {"actions": list(actions), "after": after}}


def rules(findings):
    return sorted({(f.rule, f.severity) for f in findings})


def test_compliant_plan_has_no_findings():
    p = plan(rc("module.b.aws_s3_bucket.this", "aws_s3_bucket", {"tags": TAGS, "tags_all": TAGS}))
    assert policy.check_plan(p) == []


def test_missing_tags_block():
    p = plan(rc("module.b.aws_s3_bucket.this", "aws_s3_bucket", {"tags": {"owner": "x"}, "tags_all": {"owner": "x"}}))
    assert rules(policy.check_plan(p)) == [("tags", "error")]


def test_forbidden_region_blocks():
    assert rules(policy.check_plan(plan(region="us-east-1"))) == [("region", "error")]


def test_ssh_open_to_internet_blocks_but_https_is_fine():
    sg = {"tags": TAGS, "tags_all": TAGS, "ingress": [
        {"from_port": 443, "to_port": 443, "cidr_blocks": ["0.0.0.0/0"]},
        {"from_port": 22, "to_port": 22, "cidr_blocks": ["0.0.0.0/0"]},
    ]}
    found = policy.check_plan(plan(rc("module.vm.aws_security_group.this", "aws_security_group", sg)))
    assert rules(found) == [("network-exposure", "error")]
    assert "22" in found[0].message


def test_delete_needs_human_approval():
    p = plan(rc("module.b.aws_s3_bucket.this", "aws_s3_bucket", None, actions=("delete",)))
    found = policy.check_plan(p)
    assert policy.needs_approval(found) and not policy.blocking(found)


def test_raw_resource_instead_of_module_blocks():
    p = plan(rc("aws_s3_bucket.raw", "aws_s3_bucket", {"tags": TAGS, "tags_all": TAGS}))
    assert ("use-modules", "error") in rules(policy.check_plan(p))


def test_large_instance_in_dev_blocks():
    p = plan(rc("module.vm.aws_instance.this", "aws_instance", {"tags": TAGS, "tags_all": TAGS, "instance_type": "m5.4xlarge"}))
    assert ("instance-size", "error") in rules(policy.check_plan(p))


def test_secrets_in_sources(tmp_path):
    (tmp_path / "main.tf").write_text(encoding="utf-8", data='variable "x" {}\nlocals {\n  db_password = "SuperSecret123"\n}\n')
    found = policy.check_sources(tmp_path)
    assert [f.rule for f in found] == ["secrets"]
    assert found[0].address == "main.tf:3"
