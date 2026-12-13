"""Run the five demo queries and save transcripts.

  python -m agent.run_queries            (all five)
  python -m agent.run_queries --only 3   (just query 3)
"""
import argparse
import json
import sys
import time

from agent.config import TRANSCRIPTS_DIR
from agent.graph import ask, build_graph

QUERIES = [
    ("Which prompts in the wcag dataset mention fintech, and do they have screenshots?",
     ["load_prompts"]),
    ("Review the screenshot of default prompt 5 and summarise the top accessibility problems.",
     ["review_screenshot"]),
    ("For prompt 9, compare the reviews of the default, wcag and wcag_fault screenshots. "
     "Which scores best and which worst?",
     ["review_screenshot"]),
    ("Give me summary statistics for all three datasets. Did adding WCAG instructions "
     "improve the scores compared with default?",
     ["get_statistics"]),
    ("Plot the average overall score and the per-criterion scores for the three datasets "
     "and explain what the chart shows.",
     ["plot_results"]),
]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", type=int, default=None, help="run only query N (1-5)")
    args = ap.parse_args()

    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    graph = build_graph()
    summary = []
    for n, (question, expected) in enumerate(QUERIES, start=1):
        if args.only and n != args.only:
            continue
        print(f"\n=== Q{n}: {question}")
        try:
            r = ask(graph, question)
        except Exception as e:  # noqa: BLE001
            print(f"FAILED: {e}")
            summary.append({"q": n, "error": str(e)[:200]})
            continue
        tools_used = [c["tool"] for c in r["tool_calls"]]
        match = all(t in tools_used for t in expected)
        print("tools :", tools_used)
        print("steps :", r["llm_steps"], "| seconds:", r["seconds"], "| expected tools used:", match)
        print("answer:", r["answer"])

        lines = [f"# Query {n}", "", f"**Question:** {question}", "",
                 f"**Tool calls:** {len(r['tool_calls'])}  |  **LLM steps:** {r['llm_steps']}  |  "
                 f"**Seconds:** {r['seconds']}", ""]
        for c in r["tool_calls"]:
            lines.append(f"- `{c['tool']}` {json.dumps(c['args'], ensure_ascii=False)}")
        lines += ["", "**Answer:**", "", r["answer"], ""]
        (TRANSCRIPTS_DIR / f"q{n}.md").write_text("\n".join(lines), encoding="utf-8")
        summary.append({"q": n, "question": question, "expected": expected,
                        "tools_used": tools_used, "expected_tools_used": match,
                        "llm_steps": r["llm_steps"], "seconds": r["seconds"]})
        time.sleep(4)

    if not args.only:
        (TRANSCRIPTS_DIR / "summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        ok = sum(1 for s in summary if s.get("expected_tools_used"))
        print(f"\nSaved transcripts to {TRANSCRIPTS_DIR}")
        print(f"Expected tools used in {ok} of {len(summary)} queries")


if __name__ == "__main__":
    main()