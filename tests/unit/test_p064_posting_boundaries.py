"""Guard (programme 064, `T6402`): what `app/core/payments/posting.py` may import, and who may apply a declaration.

WHY. `posting.py` is the one path by which declared routes become debts, meant for callers that have no client
signature, attempt or HTTP. It stays usable by them only while it imports nothing of the payment SERVICE above it.
And `apply_declaration` checks none of its caller's duties (isolation, locks, the equivalent's `FOR SHARE`, the
`Transaction` row - its docstring), so a new caller is a decision: it is added to `_CALLERS` with those duties met.

What it checks, statically (AST - a comment, a docstring or a string does not count):

* `posting.py` imports none of `_FORBIDDEN`, whatever the form: `import`, `from ... import`, relative, at the top of the
  module or inside a function;
* under `app/`, exactly the modules of `_CALLERS` name `apply_declaration` (a call, an alias or an import).

What it does not see: an import or a call by a computed string (`importlib`, `getattr`), a forbidden module reached
THROUGH an allowed one, and whether a listed caller really meets its duties - that is the PostgreSQL tests' work.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
APP = REPO_ROOT / "app"
_POSTING = "app/core/payments/posting.py"
_FORBIDDEN = ("app.core.payments.service", "app.core.payments.router", "app.api", "app.core.simulator")
_CALLERS = {"app/core/payments/service.py"}


def _imported(source: str, *, package: str) -> set[str]:
    """Every dotted name an import statement of `source` can bring in, relative ones resolved against `package`."""

    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parents = package.split(".")
                base = ".".join([*parents[: len(parents) - node.level + 1], *([base] if base else [])])
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _forbidden_imports(source: str, *, package: str = "app.core.payments") -> list[str]:
    return sorted(
        name
        for name in _imported(source, package=package)
        if any(name == root or name.startswith(root + ".") for root in _FORBIDDEN)
    )


def _names_apply_declaration(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr == "apply_declaration":
            return True
        if isinstance(node, ast.Name) and node.id == "apply_declaration":
            return True
        if isinstance(node, ast.ImportFrom) and any(alias.name == "apply_declaration" for alias in node.names):
            return True
    return False


def test_posting_imports_nothing_of_the_service_above_it() -> None:
    source = (REPO_ROOT / _POSTING).read_text(encoding="utf-8")
    # Anti-vacuum: the scan reads this module's imports, the one inside `apply_declaration` included.
    assert {
        "app.core.ledger.book.Book",
        "app.core.money_boundary.MoneyBoundary",
        "app.core.invariants.InvariantChecker",
    } <= _imported(source, package="app.core.payments")
    assert _forbidden_imports(source) == []


def test_only_the_listed_modules_apply_a_declaration() -> None:
    files = sorted(APP.rglob("*.py"))
    assert len(files) > 100, f"only {len(files)} files scanned under {APP}"
    callers = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in files
        if _names_apply_declaration(path.read_text(encoding="utf-8"))
    }
    assert callers == _CALLERS, (
        f"modules naming `apply_declaration`: {sorted(callers)}, listed: {sorted(_CALLERS)}. A new caller owes the "
        "duties in the docstring of `apply_declaration`; this guard reads the form only and cannot see whether it meets them"
    )


@pytest.mark.parametrize(
    "violation",
    [
        "import app.core.payments.service\n",
        "from app.core.payments.service import PaymentService\n",
        "from app.core.payments import router\n",
        "from .router import PaymentRouter\n",
        "from . import service as s\n",
        "from ..simulator import runtime\n",
        "from app.api.deps import get_db\n",
        "from app import api\n",
        "async def f():\n    from app.core.simulator.models import RunRecord\n",
    ],
)
def test_a_planted_forbidden_import_is_found(violation: str) -> None:
    assert _forbidden_imports(violation), violation


def test_legal_imports_are_left_alone() -> None:
    legal = (
        "from app.core.payments.capacity import pair_capacity\n"
        "from app.core.payments import capacity\n"
        "from app.core.ledger.book import Book\n"
        "from sqlalchemy import select\n"
        '"""from app.core.payments.service import PaymentService"""\n'
    )
    assert _forbidden_imports(legal) == []


@pytest.mark.parametrize(
    "violation",
    [
        "async def f(s, d):\n    await posting.apply_declaration(s, d, payload={})\n",
        "from app.core.payments.posting import apply_declaration\n",
        "async def f(s, d):\n    await apply_declaration(s, d, payload={})\n",
        "run = posting.apply_declaration\n",
    ],
)
def test_a_planted_caller_is_found(violation: str) -> None:
    assert _names_apply_declaration(violation), violation


def test_a_mention_in_text_is_not_a_caller() -> None:
    assert not _names_apply_declaration('"""`posting.apply_declaration`"""\n# apply_declaration()\nbind_routes(s)\n')
