"""Read Panel Assistant's own import graph from its source.

Run ``python tests/import_graph.py`` to print the deferred imports, the modules
in the dependency loop, and the imports whose removal would shrink it most.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

PACKAGE = Path(__file__).parents[1] / "custom_components" / "panel_assistant"

type Edge = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Import:
    """One relative import: who asks, for which module, from where."""

    source: str
    target: str
    # The enclosing function, dotted through its classes; "" at module level.
    function: str
    line: int

    @property
    def edge(self) -> Edge:
        return self.source, self.target


def _is_type_checking(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _walk(
    node: ast.AST, scope: tuple[str, ...], in_function: bool
) -> Iterator[tuple[ast.ImportFrom, str]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ImportFrom):
            yield child, ".".join(scope) if in_function else ""
        elif isinstance(child, ast.If) and _is_type_checking(child):
            # Never runs, so it orders nothing.
            for statement in child.orelse:
                yield from _walk(statement, scope, in_function)
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield from _walk(child, (*scope, child.name), True)
        elif isinstance(child, ast.ClassDef):
            yield from _walk(child, (*scope, child.name), in_function)
        else:
            yield from _walk(child, scope, in_function)


def read_imports(package: Path = PACKAGE) -> list[Import]:
    """Return every relative import of a module of the package that can run."""
    modules = {path.stem for path in package.glob("*.py")}
    found = []
    for path in sorted(package.glob("*.py")):
        for node, function in _walk(ast.parse(path.read_text()), (), False):
            if node.level != 1:
                continue
            targets = (
                {node.module.split(".")[0]}
                if node.module
                else {
                    alias.name if alias.name in modules else "__init__"
                    for alias in node.names
                }
            )
            found += [
                Import(path.stem, target, function, node.lineno)
                for target in sorted(targets & modules)
            ]
    return found


def loops(edges: Iterable[Edge]) -> list[set[str]]:
    """Return the groups of modules that import each other, largest first."""
    graph: dict[str, set[str]] = defaultdict(set)
    for source, target in edges:
        graph[source].add(target)
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    found: list[set[str]] = []

    def visit(module: str) -> None:
        index[module] = low[module] = len(index)
        stack.append(module)
        for target in sorted(graph.get(module, ())):
            if target not in index:
                visit(target)
                low[module] = min(low[module], low[target])
            elif target in stack:
                low[module] = min(low[module], index[target])
        if low[module] == index[module]:
            group = set(stack[stack.index(module) :])
            del stack[stack.index(module) :]
            if len(group) > 1 or module in graph.get(module, ()):
                found.append(group)

    for module in sorted(graph):
        if module not in index:
            visit(module)
    return sorted(found, key=lambda group: (-len(group), min(group)))


def main() -> None:
    imports = read_imports()
    deferred = [found for found in imports if found.function]
    edges = {found.edge for found in imports}
    at_import = {found.edge for found in imports if not found.function}
    groups = loops(edges)
    print(
        f"{len({found.source for found in imports})} modules, {len(edges)} edges,"
        f" {len(deferred)} deferred imports over"
        f" {len({found.edge for found in deferred})} edges,"
        f" {len({found.edge for found in deferred} - at_import)} only deferred"
    )
    print("loops at import time:", [sorted(group) for group in loops(at_import)])
    print("loops:", [len(group) for group in groups])
    for group in groups:
        inside = {edge for edge in edges if set(edge) <= group}
        print(f"\n{len(group)} modules, {len(inside)} edges: {sorted(group)}")
        gains = sorted(
            (
                sum(map(len, loops(inside - {edge}))),
                edge,
            )
            for edge in inside
        )
        for left, edge in gains[:25]:
            kind = "import" if edge in at_import else "deferred"
            print(f"  without {edge[0]} -> {edge[1]} ({kind}): {left}")
    print()
    for found in deferred:
        note = " (also at module level)" if found.edge in at_import else ""
        print(
            f"{found.source}.py:{found.line} {found.function} -> {found.target}{note}"
        )


if __name__ == "__main__":
    main()
