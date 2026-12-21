"""Strongly connected components of a small directed graph (private to the kernel)."""
from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence


def strongly_connected[N: Hashable](order: Sequence[N], successors: Mapping[N, Sequence[N]]) -> list[list[N]]:
    """Tarjan's algorithm, recursive (the graph is the set of node types, a few dozen at most).

    Parameters
    ----------
    order : Sequence[N]
        Every node, in the order the components should be discovered (keeps the result deterministic).
    successors : Mapping[N, Sequence[N]]
        The edges: each node to the nodes it points at. Nodes missing from the mapping have none.

    Returns
    -------
    list[list[N]]
        The components, each a list of nodes. A node with no cycle through it is a component of its own.
    """
    index: dict[N, int] = {}
    low: dict[N, int] = {}
    on_stack: set[N] = set()
    stack: list[N] = []
    found: list[list[N]] = []

    def visit(node: N) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        on_stack.add(node)
        for nxt in successors.get(node, ()):
            if nxt not in index:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], index[nxt])
        if low[node] == index[node]:
            component: list[N] = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.append(member)
                if member == node:
                    break
            found.append(component)

    for node in order:
        if node not in index:
            visit(node)
    return found
