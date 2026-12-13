"""Export the LangGraph structure: Mermaid text (always) and PNG (needs internet)."""
from agent.config import DIAGRAMS_DIR
from agent.graph import build_graph

g = build_graph().get_graph()
DIAGRAMS_DIR.mkdir(parents=True, exist_ok=True)
(DIAGRAMS_DIR / "graph.mmd").write_text(g.draw_mermaid(), encoding="utf-8")
print("Saved", DIAGRAMS_DIR / "graph.mmd")
try:
    (DIAGRAMS_DIR / "graph.png").write_bytes(g.draw_mermaid_png())
    print("Saved", DIAGRAMS_DIR / "graph.png")
except Exception as e:  # noqa: BLE001
    print("PNG export failed (needs internet):", str(e)[:120])
    print("Paste graph.mmd into https://mermaid.live to get the image.")