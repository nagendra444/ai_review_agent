"""
The LangGraph agent itself — same architecture as before:

  agent (LLM reasons, may call tools) --conditional edge--> tools --> agent
                                       \\--> END (final JSON review)

This module only knows how to review a diff string. It doesn't know
anything about GitHub — that separation is what lets you reuse this
exact agent for a webhook server, a CLI, or a different git host later.
"""

import json
import subprocess
from pathlib import Path
from typing import Annotated, TypedDict

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@tool
def run_linter(file_path: str) -> str:
    """Run flake8 on a file and return its output. Use this to confirm a
    real style/error issue rather than guessing whether one exists."""
    try:
        result = subprocess.run(
            ["flake8", file_path], capture_output=True, text=True, timeout=30
        )
        return result.stdout.strip() or "No linter issues found."
    except FileNotFoundError:
        return "flake8 is not installed in this environment."
    except Exception as e:
        return f"Linter failed: {e}"


@tool
def read_file(file_path: str) -> str:
    """Read a file's full contents when the diff alone lacks enough
    context to judge whether a change is safe."""
    try:
        return Path(file_path).read_text()
    except Exception as e:
        return f"Could not read file: {e}"


TOOLS = [run_linter, read_file]


# ---------------------------------------------------------------------------
# State + prompt
# ---------------------------------------------------------------------------

class ReviewState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


BASE_PROMPT = """You are a careful senior code reviewer.

You will be given a git diff. Review only the changed lines.

Before flagging something as a real issue (not just a style opinion),
prefer to verify it: use run_linter on the affected file if you suspect a
lint issue, or read_file if you need more context than the diff gives you.

When you are done, reply with ONLY a JSON array (no prose, no markdown
fences) of objects shaped like:
[{{"file": "...", "line": 12, "severity": "high|medium|low",
  "comment": "..."}}]

If there are no issues, reply with an empty JSON array: []
"""


def load_policy() -> str:
    """Team-specific review standards, injected into the system prompt.
    Keeping this in a separate file means non-engineers can edit review
    standards without touching code."""
    policy_path = Path(__file__).parent.parent / "config" / "policy.md"
    if policy_path.exists():
        return policy_path.read_text()
    return ""


def build_system_prompt() -> str:
    policy = load_policy()
    if policy:
        return f"{BASE_PROMPT}\n\nTeam review standards to apply:\n{policy}"
    return BASE_PROMPT


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------

def build_graph():
    llm = ChatAnthropic(model="claude-sonnet-4-6", temperature=0)
    llm_with_tools = llm.bind_tools(TOOLS)

    def agent_node(state: ReviewState) -> dict:
        response = llm_with_tools.invoke(state["messages"])
        return {"messages": [response]}

    graph = StateGraph(ReviewState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(TOOLS))
    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", tools_condition)
    graph.add_edge("tools", "agent")
    return graph.compile()


_app = None


def review_diff(diff_text: str) -> list[dict]:
    """Run the agent on a diff and return a list of issue dicts."""
    global _app
    if _app is None:
        _app = build_graph()

    initial_state: ReviewState = {
        "messages": [
            SystemMessage(content=build_system_prompt()),
            HumanMessage(content=f"Here is the diff to review:\n\n{diff_text}"),
        ]
    }

    final_state = _app.invoke(initial_state)
    last_message = final_state["messages"][-1]

    try:
        return json.loads(last_message.content)
    except json.JSONDecodeError:
        print("Warning: model did not return valid JSON. Raw output:")
        print(last_message.content)
        return []
