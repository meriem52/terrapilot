# Conftest policies applied to `terraform show -json` output.
# Run: conftest test plan.json -p policies/
package main

import rego.v1

required_tags := {"owner", "environment", "cost_center"}

allowed_regions := {"eu-west-3", "eu-west-1"}

taggable(rc) if rc.change.after.tags_all != null

deny contains msg if {
	some rc in input.resource_changes
	rc.mode == "managed"
	taggable(rc)
	missing := required_tags - {k | some k, _ in rc.change.after.tags_all}
	count(missing) > 0
	msg := sprintf("%s is missing tags %v", [rc.address, missing])
}

deny contains msg if {
	some rc in input.resource_changes
	some action in rc.change.actions
	action == "delete"
	msg := sprintf("%s would be deleted: human approval required", [rc.address])
}

deny contains msg if {
	some rc in input.resource_changes
	rc.type == "aws_security_group"
	some rule in rc.change.after.ingress
	rule.from_port <= 22
	rule.to_port >= 22
	"0.0.0.0/0" in rule.cidr_blocks
	msg := sprintf("%s opens SSH to the internet", [rc.address])
}

deny contains msg if {
	region := input.configuration.provider_config.aws.expressions.region.constant_value
	not region in allowed_regions
	msg := sprintf("region %s is not allowed", [region])
}
