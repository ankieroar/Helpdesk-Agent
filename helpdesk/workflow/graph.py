"""LangGraph human-in-the-loop approval workflow. Owned by B (B3.1)."""

from typing import Any


def build_approval_graph(checkpointer: Any) -> Any:
    """Compile StateGraph with interrupt() before simulated commit."""
    raise NotImplementedError("B3.1: implement build_approval_graph in helpdesk/workflow/graph.py")
