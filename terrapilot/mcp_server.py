"""MCP server: exposes TerraPilot's tools to any MCP client (Claude Code, Claude Desktop, IDEs, other agents).

Only read-only and workspace-confined tools are exposed. ``apply`` is deliberately absent:
changing real infrastructure stays a human decision, made through ``terrapilot apply``.

Run:  terrapilot mcp            (stdio)
      terrapilot mcp --http     (streamable HTTP on :8765)
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .tools import Toolbox

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def build_server(tools: Toolbox | None = None) -> MCPServer:
    tb = tools or Toolbox()
    server = MCPServer(
        name="terrapilot",
        instructions=(
            "Tools to write Terraform for the internal cloud platform. Search and read the platform modules, "
            "read the platform rules, write files in a workspace, then run the checks and fix what they report. "
            "These tools never change real infrastructure."
        ),
    )

    @server.tool(annotations=READ_ONLY)
    def search_modules(query: str, k: int = 3) -> list[dict[str, Any]]:
        """Find the platform modules that match a need described in plain words (e.g. 'private bucket')."""
        return tb.search_modules(query, k=k)

    @server.tool(annotations=READ_ONLY)
    def read_module(name: str) -> str:
        """Documentation, inputs and example of one platform module."""
        return tb.read_module(name)

    @server.tool(annotations=READ_ONLY)
    def platform_rules() -> str:
        """Rules every configuration must follow: tags, regions, encryption, network exposure."""
        return tb.platform_rules()

    @server.tool(annotations=LOCAL_WRITE)
    def create_workspace(name: str) -> dict[str, str]:
        """Create a working directory and return its path and the module source prefix to use."""
        path = tb.create_workspace(name)
        from pathlib import Path

        return {"workspace": path, "module_source_prefix": tb.module_source(Path(path), "").rstrip("/")}

    @server.tool(annotations=LOCAL_WRITE)
    def write_terraform_files(workspace: str, files: dict[str, str]) -> list[str]:
        """Write .tf files into a workspace (file name -> content). Paths outside it are refused."""
        return tb.write_files(workspace, files)

    @server.tool(annotations=LOCAL_WRITE)
    def run_checks(workspace: str) -> dict[str, Any]:
        """terraform fmt/init/validate/plan in a sandbox, tflint, checkov and platform policies."""
        return tb.run_checks(workspace)

    @server.tool(annotations=READ_ONLY)
    def explain_plan(workspace: str) -> str:
        """What the last plan would create, change, replace or destroy."""
        return tb.explain_plan(workspace)

    @server.tool(annotations=READ_ONLY)
    def audit_trail() -> list[dict[str, Any]]:
        """Every tool call of this server session, with arguments and outcome."""
        return tb.audit.entries()

    return server


def main(http: bool = False) -> None:
    server = build_server()
    if http:
        server.run("streamable-http", port=8765)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
