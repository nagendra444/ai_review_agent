"""
The LangGraph agent — now a four-stage pipeline:

  triage --> agent (reasons, may call tools) --conditional edge--> tools --> agent
                                              \\--> summarize --> END

  - triage:    one LLM call that filters the diff down to files worth a
               close look, so the loop below doesn't waste tool calls on
               trivial changes (lockfiles, formatting-only, generated code).
  - agent/tools: the same ReAct loop as before, scoped to the triaged diff.
  - summarize: one LLM call that turns the raw line-level findings into a
               short PR-level verdict, separate from the inline comments.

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
# Tools (used by the agent/tools loop)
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
# State
# ---------------------------------------------------------------------------

class ReviewState(TypedDict):
    diff: str                              # raw diff, set once at the start
    changes_overview: str                  # plain "what this PR does" comment
    triage_notes: str                      # what triage decided to focus on
    messages: Annotated[list[AnyMessage], add_messages]
    findings: list[dict]                   # raw line-level issues
    summary: str                           # PR-level risk verdict, set at the end


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

CHANGES_OVERVIEW_PROMPT = """You are writing a plain-language summary of what
a PR changes, for teammates who haven't looked at the diff yet.

Describe WHAT changed, not whether it's good or risky — that's handled
elsewhere. Write 3-6 bullet points covering the key changes (new features,
files touched and why, behavior changes, refactors). No verdict, no issues,
no risk assessment — purely descriptive.

Reply with plain text only (markdown bullets are fine), no JSON.
"""

TRIAGE_PROMPT = """You are triaging a git diff before a full code review.

Identify which changed files/hunks are worth a close review, and which can
be skipped (e.g. lockfiles, auto-generated files, pure formatting/whitespace
changes, version bumps with no logic change).

Reply with ONLY plain text (no JSON) summarizing:
- which files need a close look, and briefly why
- which files can be skipped, and briefly why

Keep it under ~150 words. This note will be handed to the reviewer next, so
be concrete about what to focus on.
"""

REVIEW_PROMPT = """You are a careful senior code reviewer.

You will be given a git diff and a triage note pointing out what's worth a
close look. Focus your review on the files/areas the triage note flags —
don't spend effort re-litigating what it said is safe to skip.

Before flagging something as a real issue (not just a style opinion),
prefer to verify it: use run_linter on the affected file if you suspect a
lint issue, or read_file if you need more context than the diff gives you.

When you are done, reply with ONLY a JSON array (no prose, no markdown
fences) of objects shaped like:
[{{"file": "...", "line": 12, "severity": "high|medium|low",
  "comment": "..."}}]

If there are no issues, reply with an empty JSON array: []
"""

SUMMARY_PROMPT = """You are writing the top-level summary comment for a PR
review. You've been given the list of specific issues already found
(these will be posted separately as inline comments — do not repeat them
line by line).

Write a short summary (3-5 sentences) covering:
- overall risk level of this change (low/medium/high) and why
- the single most important thing to fix before merging, if anything
- a one-line verdict (e.g. "Looks good with minor nits" or "Needs another
  pass before merging")

Reply with plain text only, no JSON, no markdown headers.
"""


def load_policy() -> str:
    """Team-specific review standards, injected into the review prompt.
    Kept in a separate file so non-engineers can edit standards without
    touching code."""
    policy_path = Path(__file__).parent.parent / "config" / "policy.md"
    if policy_path.exists():
        return policy_path.read_text()
    return ""


def build_review_system_prompt() -> str:
    policy = load_policy()
    if policy:
        return f"{REVIEW_PROMPT}\n\nTeam review standards to apply:\n{policy}"
    return REVIEW_PROMPT


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------

def build_graph():
    llm = ChatAnthropic(model="claude-sonnet-4-6", temperature=0)
    llm_with_tools = llm.bind_tools(TOOLS)

    # --- overview node: plain "what changed" comment, independent of triage ---
    def changes_overview_node(state: ReviewState) -> dict:
        response = llm.invoke([
            SystemMessage(content=CHANGES_OVERVIEW_PROMPT),
            HumanMessage(content=f"Diff:\n\n{state['diff']}"),
        ])
        return {"changes_overview": response.content}

    # --- triage node: filters/prioritizes before the loop starts ---
    def triage_node(state: ReviewState) -> dict:
        response = llm.invoke([
            SystemMessage(content=TRIAGE_PROMPT),
            HumanMessage(content=f"Diff:\n\n{state['diff']}"),
        ])
        return {"triage_notes": response.content}

    # --- agent node: same reasoning step as before, now diff + triage note ---
    def agent_node(state: ReviewState) -> dict:
        if not state["messages"]:
            # first pass through the loop: seed the conversation
            seed = [
                SystemMessage(content=build_review_system_prompt()),
                HumanMessage(
                    content=(
                        f"Triage notes:\n{state['triage_notes']}\n\n"
                        f"Diff to review:\n\n{state['diff']}"
                    )
                ),
            ]
            response = llm_with_tools.invoke(seed)
            return {"messages": seed + [response]}
        response = llm_with_tools.invoke(state["messages"])
        return {"messages": [response]}

    # --- parse findings once the loop is done, before summarizing ---
    def parse_findings_node(state: ReviewState) -> dict:
        last_message = state["messages"][-1]
        try:
            findings = json.loads(last_message.content)
        except json.JSONDecodeError:
            print("Warning: model did not return valid JSON. Raw output:")
            print(last_message.content)
            findings = []
        return {"findings": findings}

    # --- summarize node: PR-level verdict from the findings list ---
    def summarize_node(state: ReviewState) -> dict:
        response = llm.invoke([
            SystemMessage(content=SUMMARY_PROMPT),
            HumanMessage(content=f"Issues found:\n{json.dumps(state['findings'], indent=2)}"),
        ])
        return {"summary": response.content}

    graph = StateGraph(ReviewState)
    graph.add_node("changes_overview", changes_overview_node)
    graph.add_node("triage", triage_node)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(TOOLS))
    graph.add_node("parse_findings", parse_findings_node)
    graph.add_node("summarize", summarize_node)

    graph.set_entry_point("changes_overview")
    graph.add_edge("changes_overview", "triage")
    graph.add_edge("triage", "agent")
    graph.add_conditional_edges(
        "agent", tools_condition,
        {"tools": "tools", END: "parse_findings"},
    )
    graph.add_edge("tools", "agent")
    graph.add_edge("parse_findings", "summarize")
    graph.add_edge("summarize", END)

    return graph.compile()


_app = None


def review_diff(diff_text: str) -> dict:
    """Run the full pipeline on a diff.

    Returns: {"findings": [...], "summary": "...", "triage_notes": "...",
              "changes_overview": "..."}
    """
    global _app
    if _app is None:
        _app = build_graph()

    initial_state: ReviewState = {
        "diff": diff_text,
        "changes_overview": "",
        "triage_notes": "",
        "messages": [],
        "findings": [],
        "summary": "",
    }

    final_state = _app.invoke(initial_state)
    return {
        "findings": final_state["findings"],
        "summary": final_state["summary"],
        "triage_notes": final_state["triage_notes"],
        "changes_overview": final_state["changes_overview"],
    }
