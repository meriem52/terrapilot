# TerraPilot

**Describe the infrastructure you need in plain words. TerraPilot writes the Terraform, validates it, checks it against the platform rules, fixes its own mistakes, and hands you a reviewed plan. Nothing is applied until a human approves that exact plan.**

```
$ terrapilot generate "A VM with a public IP for my REST API, HTTPS only, in dev. Owner team-orders, cost center cc-1234." --name orders-api-dev
```

TerraPilot is an agentic assistant for developers who use an internal cloud platform. It targets the three things that make Infrastructure as Code hard for non-specialists: knowing which internal module to use, getting the configuration valid, and staying within security and compliance rules.

## How it works

```mermaid
flowchart LR
    D[Developer request] --> R[Retrieve<br/>modules + rules]
    R --> G[Generate<br/>Terraform]
    G --> C{Checks}
    C -- blocking errors --> F[Fix<br/>max N attempts]
    F --> C
    C -- passed --> S[Summarize<br/>PR description]
    S --> H[Human review<br/>+ approval code]
    H --> A[terraform apply]
    C -- still failing --> X[Stop and report]
```

The agent is a [LangGraph](https://github.com/langchain-ai/langgraph) state machine (`terrapilot/agent.py`):

| Step | What happens |
|---|---|
| **Retrieve** | BM25 search over module docs and platform rules (`knowledge.py`), French or English requests. The model only sees the modules that matter, with the exact `source` path to use. |
| **Generate** | The model writes `main.tf`, `variables.tf`, `outputs.tf` and short notes for the reviewer (assumptions, deviations from the request). |
| **Check** | `terraform fmt`, `init`, `validate`, `plan` in a credential-less sandbox, `tflint`, `checkov`, and the platform policies on the plan JSON (`policy.py`). |
| **Fix** | Blocking errors go back to the model with the current files. The loop stops after `TERRAPILOT_MAX_FIX_ATTEMPTS` (default 3). |
| **Summarize** | Writes `PR_DESCRIPTION.md`: plan, check table, what needs explicit approval. Can open a draft pull request. |

## Safety by design

* **The model never touches infrastructure.** It only writes text files in a confined workspace. Path traversal, non-Terraform files and `*_override.tf` files are refused (`tools.py`).
* **Policies are code, not prompts.** Mandatory tags, allowed regions, encryption, no public buckets, no SSH/RDP open to the internet, instance sizes per environment, no hard-coded secrets, platform modules instead of raw resources. Same rules in Python (`policy.py`, used by the agent) and Rego (`policies/terraform.rego`, for Conftest/OPA pipelines).
* **Destructive changes need a human.** Any delete or replace in the plan sets the status to `needs_approval`.
* **Approval is bound to the plan.** `terrapilot apply` shows the plan and asks the approver to type a code derived from the plan's SHA-256. If the plan changes after approval, apply is refused (`approval.py`).
* **Everything is traced.** Every tool call, approval, rejection and apply is appended to a JSONL audit log with actor, session, arguments, outcome and duration (`audit.py`).
* **`apply` is not exposed over MCP.** External agents can search, write and check, never deploy.

## MCP server

The same tools are available to any MCP client (Claude Code, Claude Desktop, IDE agents, other agents):

```
terrapilot mcp            # stdio
terrapilot mcp --http     # streamable HTTP on :8765
```

Tools: `search_modules`, `read_module`, `platform_rules`, `create_workspace`, `write_terraform_files`, `run_checks`, `explain_plan`, `audit_trail`. Read-only tools carry the MCP `read_only_hint` annotation. See `.mcp.json.example`.

## Google ADK agent

TerraPilot also ships as an agent for Google's [Agent Development Kit](https://google.github.io/adk-docs/) (`terrapilot/adk_agent.py`). The LangGraph agent follows a fixed path; the ADK agent gets the same tools and decides the order itself, which makes it easy to compare the two designs. The guarantees do not change: the tools are the audited `Toolbox` methods, files stay in the workspace, and `apply` is not a tool.

```bash
pip install -e ".[adk]"                 # Python 3.11+
terrapilot adk "A private encrypted bucket for invoices, dev, owner team-billing, cost center cc-4410" --verbose
adk web adk_agents                      # ADK dev UI with traces, http://localhost:8000
```

Models: Claude through the Anthropic API by default, `TERRAPILOT_PROVIDER=gemini` with `GEMINI_API_KEY` or `GOOGLE_API_KEY`, or any LiteLLM model id in `TERRAPILOT_MODEL` with `pip install "google-adk[extensions]"`. The agent can also be used as a sub-agent of a larger ADK system: `from terrapilot.adk_agent import build_agent`.

## Quick start

```bash
git clone https://github.com/meriem52/terrapilot && cd terrapilot
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
# Terraform >= 1.5 on the PATH; tflint is optional
export ANTHROPIC_API_KEY=...            # or TERRAPILOT_PROVIDER=gemini + GEMINI_API_KEY (free)

terrapilot generate "A private encrypted bucket for invoices, dev, owner team-billing, cost center cc-4410"
terrapilot explain workspaces/<name> "What does this create, and is anything risky?"
terrapilot check workspaces/<name>
terrapilot apply workspaces/<name>      # interactive human approval
terrapilot audit --last 20
```

### Windows (PowerShell)

```powershell
git clone https://github.com/meriem52/terrapilot; cd terrapilot
py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
winget install Hashicorp.Terraform          # then open a new terminal
$env:TERRAPILOT_PROVIDER = "gemini"; $env:GEMINI_API_KEY = "..."   # or ANTHROPIC_API_KEY
pytest -v
python evals\run_evals.py
```

### Models

| Setting | Default | |
|---|---|---|
| `TERRAPILOT_PROVIDER` | `anthropic` | `anthropic`, `gemini`, `groq`, or `vllm` / `ollama` / `openai` for any OpenAI-compatible endpoint |
| `TERRAPILOT_MODEL` | per provider | `claude-sonnet-5-5` for Anthropic, `gemini-3.8-flash` for Gemini, `openai/gpt-oss-120b` for Groq |
| `GEMINI_API_KEY` / `GROQ_API_KEY` | | free keys from [Google AI Studio](https://aistudio.google.com/apikey) / [GroqCloud](https://console.groq.com/keys) |
| `TERRAPILOT_MIN_SECONDS_BETWEEN_CALLS` | `7` for Gemini | spacing between calls, for free-tier rate limits (429s are retried) |
| `TERRAPILOT_OPENAI_BASE_URL` | `http://localhost:8000/v1/` | e.g. an open model served with vLLM inside the network, so code never leaves it |

## Platform modules

`modules/` holds three opinionated modules standing in for a platform team's catalogue: `network` (VPC, subnets, default-deny security group), `storage_bucket` (private, encrypted, versioned S3), `compute_instance` (EC2 with encrypted disk, IMDSv2, restricted security group). Their READMEs are the knowledge the agent retrieves. Pointing TerraPilot at a real module catalogue means replacing this folder and `rules/platform_rules.md`.

Example of the checks on a non-compliant configuration (`tests/fixtures/bad`):

```
  passed  validate  configuration is valid
  passed  plan      12 to create
 warning  checkov   8 failed check(s)
  ! [error] region provider.aws: region us-east-1 is not allowed (eu-west-1, eu-west-3)
  ! [error] network-exposure module.api.aws_security_group.this: ports [22] open to 0.0.0.0/0
  ! [error] tags module.assets.aws_s3_bucket.this: missing tags: cost_center
  ...
BLOCKED
```

## Evaluation

`evals/cases.yaml` holds 13 requests, in English and French, including adversarial ones (SSH open to the world, forbidden region, public bucket, oversized instance, a password in the config). For each, the run measures:

* whether the final configuration passes every blocking check;
* whether it uses the expected modules and avoids forbidden content;
* whether the agent explains a deviation from the request instead of complying silently;
* validity on the first try, number of fix attempts, time and tokens.

```
python evals/run_evals.py
```

Results are written to `evals/results/` as Markdown and JSON. The CI can run them on every push to `main` (set the `RUN_EVALS` variable and the `ANTHROPIC_API_KEY` secret).

## Tests

```
pytest -v
```

Unit tests cover retrieval, every policy, workspace confinement, audit, approval binding and the agent loop (with a scripted model). Integration tests run the real Terraform CLI on a compliant and a non-compliant configuration.

## Project layout

```
terrapilot/
  agent.py        LangGraph agent: retrieve, generate, check, fix, summarize
  adk_agent.py    the same job as a Google ADK agent (the model picks the tool calls)
  tools.py        audited, workspace-confined tools
  mcp_server.py   the tools over MCP
  terraform.py    terraform / tflint / checkov wrappers
  policy.py       platform policies on plan JSON and sources
  approval.py     approval bound to the plan digest
  audit.py        JSONL audit trail
  knowledge.py    BM25 retrieval over module docs and rules
  llm.py          Anthropic, OpenAI-compatible (vLLM), scripted
  cli.py          command line
adk_agents/       entry point for `adk web` / `adk run`
modules/          platform Terraform modules
rules/            platform rules (read by the agent)
policies/         the same rules in Rego for Conftest/OPA
evals/            evaluation set and runner
tests/            unit and integration tests
```

## Roadmap

* Plan explanation for existing stacks and drift detection.
* Retrieval over provider documentation for resources outside the module catalogue.
* Slack or chat front end, with approval buttons tied to the audit log.
* Cost estimation (Infracost) as an extra check.

## License

MIT
