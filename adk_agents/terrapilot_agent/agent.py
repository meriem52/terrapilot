"""Entry point for the ADK developer tools.

    pip install -e ".[adk]"
    export ANTHROPIC_API_KEY=...              # or TERRAPILOT_PROVIDER=gemini + GEMINI_API_KEY (free)
    adk web adk_agents                        # chat UI with traces, at http://localhost:8000
    adk run adk_agents/terrapilot_agent       # same agent in the terminal
"""

from terrapilot.adk_agent import build_agent

root_agent = build_agent()
