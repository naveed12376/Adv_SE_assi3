"""LangGraph agent: state, LLM node, ToolNode and the graph."""
import sys
import time
from typing import Annotated

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from typing_extensions import TypedDict

from agent.config import GEMINI_MODEL, RECURSION_LIMIT
from agent.tools import TOOLS

SYSTEM_PROMPT = """You are the UI Accessibility Audit Agent.
You evaluate web UI screenshots that Google Stitch generated from three prompt sets:
- default: ordinary UI prompts
- wcag: the same kind of prompts with WCAG accessibility requirements added
- wcag_fault: prompts with accessibility faults deliberately injected
Each dataset has 30 prompts, numbered from 1. Screenshots are scored by a vision model
on five WCAG criteria (contrast, text_size, hierarchy, color_independence, interactive_clarity).

Rules:
1. Always use tools for prompts, scores and statistics. Never invent numbers.
2. For one screenshot use review_screenshot. For aggregate or comparison questions use get_statistics.
3. To draw a chart use plot_results, and mention the chart file path in your answer.
4. To compare datasets on one prompt number, call review_screenshot once per dataset.
5. Finish with a short, clear answer that cites the prompt numbers and scores you used."""


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]


llm = ChatGoogleGenerativeAI(model=GEMINI_MODEL, max_retries=3, timeout=120)
llm_with_tools = llm.bind_tools(TOOLS)


def llm_node(state: AgentState):
    msgs = [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
    return {"messages": [llm_with_tools.invoke(msgs)]}


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("llm", llm_node)
    g.add_node("tools", ToolNode(TOOLS))
    g.add_edge(START, "llm")
    g.add_conditional_edges("llm", tools_condition)   # -> "tools" or END
    g.add_edge("tools", "llm")                        # loop back for multi-step work
    return g.compile()


def msg_text(m) -> str:
    c = m.content
    if isinstance(c, str):
        return c
    parts = []
    for b in c:
        if isinstance(b, str):
            parts.append(b)
        elif isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "".join(parts)


def ask(graph, question: str) -> dict:
    """Run one question; return answer, tool-call trace and timing."""
    t0 = time.time()
    result = graph.invoke({"messages": [HumanMessage(content=question)]},
                          config={"recursion_limit": RECURSION_LIMIT})
    msgs = result["messages"]
    calls = [{"tool": c["name"], "args": c["args"]}
             for m in msgs if isinstance(m, AIMessage)
             for c in (m.tool_calls or [])]
    answer = ""
    for m in reversed(msgs):
        if isinstance(m, AIMessage) and msg_text(m).strip():
            answer = msg_text(m).strip()
            break
    return {
        "question": question,
        "answer": answer,
        "tool_calls": calls,
        "llm_steps": sum(isinstance(m, AIMessage) for m in msgs),
        "seconds": round(time.time() - t0, 1),
        "messages": msgs,
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    q = " ".join(sys.argv[1:]) or "Which prompts in the wcag dataset mention fintech?"
    r = ask(build_graph(), q)
    print("TOOLS:", [c["tool"] for c in r["tool_calls"]])
    print(r["answer"])