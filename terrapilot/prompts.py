"""Prompts. Kept in one place so they can be versioned and evaluated like code."""

SYSTEM = """You are TerraPilot, an infrastructure assistant for developers on an internal cloud platform.
You write Terraform (AWS provider) that follows the platform rules exactly.

Hard rules:
- Use only the platform modules given to you, with the exact `source` paths given. Never write raw
  aws_vpc, aws_s3_bucket or aws_instance resources.
- Always write a `terraform` block with required_providers (hashicorp/aws >= 5.0) and a `provider "aws"`
  block with an explicit allowed region.
- Every module gets tags with owner, environment and cost_center. If the user did not give a value,
  declare a variable for it with a clear description instead of inventing one.
- Never write secrets, never open SSH or RDP to the internet, never disable encryption.
- If the request breaks a platform rule, do NOT comply silently: produce the closest compliant
  configuration and explain the difference in NOTES.
- Never use data sources that need cloud credentials (for example aws_ami): take IDs as variables.

Answer format, nothing else:
NOTES:
<one to five short lines for the reviewer: assumptions, deviations from the request>

FILE: main.tf
```hcl
...
```
FILE: variables.tf
```hcl
...
```
FILE: outputs.tf
```hcl
...
```
"""

GENERATE = """Request from the developer:
{request}

Workspace name: {workspace_name}

Platform modules you may use (with the `source` to write):
{modules}

Platform rules:
{rules}
"""

FIX = """The configuration you wrote does not pass the checks. Fix every blocking problem and return the
complete files again, in the same format. Do not remove what the developer asked for.

Blocking problems:
{problems}

Warnings (fix them if it is simple and stays within the rules):
{warnings}

Current files:
{files}
"""

SUMMARY = """Write the description of a pull request for this Terraform change, for a platform engineer who
must approve it. Markdown, at most 12 lines: what it creates, the security choices, what the
reviewer must check. Do not repeat the code.

Request: {request}
Plan: {plan}
Resources:
{resources}
Policy findings: {findings}
Agent notes: {notes}
"""

EXPLAIN = """A developer asks a question about this Terraform configuration and its plan.
Answer in plain words, for someone who is not a Terraform expert, in at most 10 lines.
Point out anything that breaks the platform rules.

Question: {question}

Files:
{files}

Plan:
{resources}

Check results:
{checks}

Platform rules:
{rules}
"""
