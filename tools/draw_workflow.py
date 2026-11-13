"""Write the workflow diagram from the compiled LangGraph graph to docs/workflow.mmd.

The diagram is generated from the code, so it can't drift from the build. Rendered
locally (draw_mermaid returns text; nothing is sent to an online renderer).
    uv run python tools/draw_workflow.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.bedrock import Bedrock  # noqa: E402
from app.workflow import build_graph  # noqa: E402


class _Unused:
    def converse(self, **kwargs):
        raise RuntimeError("drawing only")


graph = build_graph(Bedrock(client=_Unused(), model_id="-"), {}, lambda: None, guard=lambda t: None)
out = ROOT / "docs" / "workflow.mmd"
out.write_text(graph.get_graph().draw_mermaid(), encoding="utf-8")
print(f"wrote {out.relative_to(ROOT)}")
