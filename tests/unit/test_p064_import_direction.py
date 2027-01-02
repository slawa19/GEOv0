"""Guard (programme 064, T6401, F4): the direction of imports between the layers of `app/`.

What it checks, statically (AST - a comment or a docstring does not count), over every `app/**/*.py`:

1. `app.core` does not import `app.api`, `app.main`, `app.application` or `app.hub_app`;
2. `app.core` outside `app.core.simulator` does not import `app.core.simulator`;
3. `app.db`, `app.utils` and `app.schemas` do not import `app.core`;
4. no execution cycle: the import graph inside `app/` has no strongly connected component of more than one module.

Relative imports are resolved, and `from pkg import name` is an import of `pkg.name` when that module exists (of `pkg`
otherwise). Imports under `if TYPE_CHECKING:` are never executed and count in no rule. Deferred imports (inside a
function) count in ALL four rules: rules 1-3 are about dependencies, and an "execution cycle" is a cycle of imports
that RUN - a deferred import runs too, it only postpones the cycle past module loading.

What it does not see: `importlib`/`__import__` with a string, and the implicit execution of parent packages'
`__init__` (`import a.b.c` is an edge to `a.b.c` only). Rule 4 reports one cycle at a time.

Anti-vacuum: the known modules are among those read, and the same check function reports a planted violation of
each rule in a synthetic tree.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _within(module: str, *packages: str) -> bool:
    return any(module == package or module.startswith(package + ".") for package in packages)


def _broken_rule(source: str, target: str) -> str | None:
    if _within(source, "app.core") and _within(target, "app.api", "app.main", "app.application", "app.hub_app"):
        return "rule 1: app.core must not import the application layer"
    if _within(source, "app.core") and not _within(source, "app.core.simulator") and _within(target, "app.core.simulator"):
        return "rule 2: app.core outside the simulator must not import app.core.simulator"
    if _within(source, "app.db", "app.utils", "app.schemas") and _within(target, "app.core"):
        return "rule 3: app.db, app.utils and app.schemas must not import app.core"
    return None


def _import_nodes(node: ast.AST) -> Iterator[ast.Import | ast.ImportFrom]:
    """Every import statement that can run: the body of `if TYPE_CHECKING:` is left out, its `else` is not."""

    if isinstance(node, (ast.Import, ast.ImportFrom)):
        yield node
        return
    children = ast.iter_child_nodes(node)
    if isinstance(node, ast.If):
        test = node.test
        if getattr(test, "id", getattr(test, "attr", None)) == "TYPE_CHECKING":
            children = iter(node.orelse)
    for child in children:
        yield from _import_nodes(child)


def _targets(node: ast.Import | ast.ImportFrom, package: str, modules: set[str]) -> Iterator[str]:
    if isinstance(node, ast.Import):
        yield from (alias.name for alias in node.names)
        return
    base = node.module or ""
    if node.level:
        parts = package.split(".")
        base = ".".join(parts[: len(parts) - node.level + 1] + ([base] if base else []))
    for alias in node.names:
        submodule = f"{base}.{alias.name}"
        yield submodule if submodule in modules else base


def _module_name(path: str) -> str:
    return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _violations(sources: dict[str, str]) -> list[str]:
    """`sources`: repository-relative posix path (`app/.../x.py`) -> source text."""

    modules = {_module_name(path) for path in sources}
    graph: dict[str, dict[str, int]] = {}  # module -> {imported app module: first line}
    problems: list[str] = []
    for path, text in sorted(sources.items()):
        module = _module_name(path)
        package = module if path.endswith("/__init__.py") else module.rpartition(".")[0]
        edges = graph.setdefault(module, {})
        for node in _import_nodes(ast.parse(text, filename=path)):
            for target in dict.fromkeys(_targets(node, package, modules)):
                if rule := _broken_rule(module, target):
                    problems.append(f"{module}:{node.lineno} imports {target} - {rule}")
                if target in modules and target != module:
                    edges.setdefault(target, node.lineno)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        cycle = error.args[1][::-1]  # graphlib lists it from the imported module to the importer
        steps = ", ".join(f"{source}:{graph[source][target]} imports {target}" for source, target in zip(cycle, cycle[1:]))
        problems.append(f"{steps} - rule 4: execution import cycle")
    return problems


def test_imports_of_app_follow_the_layer_direction_and_have_no_cycle() -> None:
    sources = {
        path.relative_to(REPO_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in (REPO_ROOT / "app").rglob("*.py")
    }
    seen = {_module_name(path) for path in sources}
    known = {"app.core.payments.service", "app.core.simulator.tick", "app.db.models.debt", "app.api.v1.simulator"}
    assert known <= seen, f"not read: {sorted(known - seen)}"
    problems = _violations(sources)
    assert problems == [], "\n".join(problems)


def _tree(**changed: str) -> dict[str, str]:
    """A small clean `app/`; a keyword (`core__pay` -> `app/core/pay.py`) replaces one file."""

    names = ("__init__", "main", "application", "hub_app", "api/__init__", "api/route", "core/__init__", "core/pay",
             "core/simulator/__init__", "core/simulator/tick", "db/__init__", "utils/__init__", "schemas/__init__")
    sources = {f"app/{name}.py": "" for name in names}
    sources.update({f"app/{key.replace('__', '/')}.py": text for key, text in changed.items()})
    return sources


def test_a_planted_violation_of_each_rule_is_reported() -> None:
    assert _violations(_tree()) == []
    planted = [
        ({"core__pay": "import app.api.route"}, "app.core.pay:1 imports app.api.route - rule 1"),
        ({"core__pay": "from app import main"}, "app.core.pay:1 imports app.main - rule 1"),
        ({"core__pay": "from app.application import build"}, "app.core.pay:1 imports app.application - rule 1"),
        ({"core__pay": "def f():\n    from .. import hub_app"}, "app.core.pay:2 imports app.hub_app - rule 1"),
        ({"core__pay": "from .simulator import tick"}, "app.core.pay:1 imports app.core.simulator.tick - rule 2"),
        ({"core__pay": "def f():\n    from app.core.simulator.tick import x"}, "app.core.pay:2 imports"),
        ({"db__x": "from app.core import pay"}, "app.db.x:1 imports app.core.pay - rule 3"),
        ({"utils__x": "from ..core.pay import x"}, "app.utils.x:1 imports app.core.pay - rule 3"),
        ({"schemas__x": "async def f():\n    import app.core"}, "app.schemas.x:2 imports app.core - rule 3"),
        ({"core__pay": "from . import other", "core__other": "from .pay import x"}, "rule 4"),
        ({"core__pay": "from app.core import other", "core__other": "def f():\n    import app.core.pay"}, "rule 4"),
    ]
    for changed, expected in planted:
        problems = _violations(_tree(**changed))
        assert len(problems) == 1 and expected in problems[0], f"{changed}: {problems}"


def test_type_checking_imports_are_not_counted_but_their_else_is() -> None:
    guarded = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from app import main\n"
    assert _violations(_tree(core__pay=guarded)) == []
    assert _violations(_tree(core__pay=guarded.replace("if TYPE", "if typing.TYPE"))) == []
    assert "app.core.pay:5 imports app.main" in _violations(_tree(core__pay=guarded + "else:\n    from app import main"))[0]
    cycle = _tree(core__pay="if TYPE_CHECKING:\n    from . import other", core__other="from . import pay")
    assert _violations(cycle) == []
