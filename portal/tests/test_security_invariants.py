"""Executable security invariants for the control plane (ADR 0008).

Two properties that every future change has to keep, expressed as guards rather
than as examples:

1. A mutating dashboard route validates CSRF, and a control-plane route requires
   an operator session. Both are "the handler remembers to call the helper"
   patterns, which is exactly the kind that decays silently.
2. A query that reads a customer-scoped table filters on the customer, or is listed
   here with a reason.

Both guards read the code rather than exercising it, so a route or a query added
next month is covered the day it lands. Their allow-lists are asserted to still
resolve, so an entry cannot rot into a silent pass.
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from stafett.adapters.web import routes as web_routes

# ``routes`` is a package: its own directory holds one module per route group.
ROUTES_DIR = Path(web_routes.__file__).parent
PERSISTENCE = ROUTES_DIR.parents[1] / "persistence"

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Either name satisfies the CSRF guard. ``POST /login`` calls ``csrf_valid``
# directly because a stale token there re-renders the form instead of dead-ending
# in a 403 (routes.py), which is a deliberate usability call on a route that
# grants no privilege until the credential checks out.
CSRF_HELPERS = frozenset({"_check_csrf", "csrf_valid"})

# ``_require_staff`` calls ``_require_operator`` first, then narrows to staff.
OPERATOR_HELPER = frozenset({"_require_operator", "_require_staff"})

# Control-plane routes that are reachable without a session, each for a stated
# reason. Anything not listed here must guard itself.
ANONYMOUS_BY_DESIGN: Mapping[tuple[str, str], str] = {
    ("GET", "/robots.txt"): (
        "a crawl policy is only useful to a caller that has no session, and "
        "this one is a constant that reads nothing"
    ),
    ("GET", "/login"): "the login form is where an anonymous caller lands",
    ("POST", "/login"): "submitting a credential is how a session is obtained",
    ("GET", "/login/verify"): "redeeming an emailed link creates the session",
    ("POST", "/logout"): (
        "logging out an already-dead session must clear the cookie rather than "
        "bounce to /login"
    ),
}

# Tables whose rows belong to exactly one customer. A statement that names one of
# these has to say which customer it means.
CUSTOMER_SCOPED_TABLES = frozenset({"stafett_accounts"})

# Queries that touch a customer-scoped table without filtering on the customer, and
# why that is correct. Every entry is a place where the boundary is enforced
# somewhere else; the reason says where.
UNSCOPED_BY_DESIGN: Mapping[str, str] = {
    "accounts.AccountQueries.find_by_email": (
        "the address is the identity being resolved: this query is what produces "
        "a customer, so it cannot filter on one"
    ),
    "accounts.AccountQueries.touch_login": (
        "keyed by an account id that was just authenticated by redeeming a link"
    ),
    "accounts.AccountQueries.list_all": (
        "the operator overview: served only to the staff login (_require_staff), "
        "never to a customer session"
    ),
    "accounts.AccountQueries.purge_deleted_before": (
        "retention sweep: deliberately cross-customer, like the login-link expiry "
        "sweep it runs alongside"
    ),
}

_CUSTOMER_PREDICATE = re.compile(r"\b(\w+\.)?customer_id\s*=", re.IGNORECASE)
# A statement, not a mention. ``"DELETE 1"`` is an asyncpg status tag and a
# docstring can say "insert"; both start or contain the keyword without being
# SQL. Requiring a clause keyword as well separates them.
_SQL_STATEMENT = re.compile(
    r"^\s*(with|select|insert|update|delete)\b.*\b(from|into|set|where|values)\b",
    re.IGNORECASE | re.S,
)
_INSERT_STATEMENT = re.compile(r"^\s*(with\b.*?\)\s*)?insert\b", re.IGNORECASE | re.S)


# ------------------------------------------------------------------ helpers


def _calls_any(endpoint: Callable[..., object], names: frozenset[str]) -> bool:
    """Whether ``endpoint`` calls one of ``names`` directly in its own body.

    Deliberately not transitive. A guard that follows helper calls would accept
    an indirection, and an indirection is how this check gets lost.
    """
    source = textwrap.dedent(inspect.getsource(endpoint))
    tree = ast.parse(source)
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in names
        for node in ast.walk(tree)
    )


def _control_plane_routes() -> list[APIRoute]:
    return [route for route in web_routes.router.routes if isinstance(route, APIRoute)]


def _public_routes() -> list[APIRoute]:
    """Everything served without a session: the site."""
    return [
        route
        for route in web_routes.public_router.routes
        if isinstance(route, APIRoute)
    ]


def _methods(route: APIRoute) -> frozenset[str]:
    return frozenset(route.methods or ())


def _identify(route: APIRoute) -> str:
    shown = _methods(route) & MUTATING_METHODS or _methods(route)
    return f"{sorted(shown)} {route.path}"


def _persistence_modules() -> Iterator[Path]:
    for path in sorted(PERSISTENCE.glob("*.py")):
        if path.name != "__init__.py":
            yield path


def _module_constants(tree: ast.Module) -> dict[str, str]:
    """Module-level ``NAME = "sql fragment"`` bindings, for f-string queries."""
    constants: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
            continue
        if not isinstance(node.value.value, str):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                constants[target.id] = node.value.value
    return constants


def _sql_strings(node: ast.AST, constants: Mapping[str, str]) -> list[str]:
    """Every SQL statement literal in ``node``, with known constants inlined.

    An interpolation that is not a resolvable module-level name yields the empty
    string for that slot, so the statement reads as *missing* a predicate rather
    than as having one. Conservative on purpose: unresolvable interpolation
    means the guard cannot prove anything, and unproven fails.
    """
    found: list[str] = []
    # An f-string's own pieces are Constant nodes too, so they have to be
    # skipped once the whole string has been assembled — otherwise a query reads
    # as several fragments, none of which carries the predicate.
    inside_fstring: set[int] = set()

    for child in ast.walk(node):
        if not isinstance(child, ast.JoinedStr):
            continue
        parts: list[str] = []
        for value in child.values:
            inside_fstring.add(id(value))
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue) and isinstance(
                value.value, ast.Name
            ):
                parts.append(constants.get(value.value.id, ""))
        found.append("".join(parts))

    found.extend(
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant)
        and isinstance(child.value, str)
        and id(child) not in inside_fstring
    )
    return [text for text in found if _SQL_STATEMENT.match(text)]


@pytest.fixture(scope="module")
def queries() -> list[tuple[str, list[str], bool]]:
    """Every persistence method that runs SQL.

    Yields ``(qualified_name, statements, takes_a_customer)``.
    """
    collected: list[tuple[str, list[str], bool]] = []
    for path in _persistence_modules():
        tree = ast.parse(path.read_text(), filename=str(path))
        constants = _module_constants(tree)
        for klass in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for method in klass.body:
                if not isinstance(method, ast.AsyncFunctionDef | ast.FunctionDef):
                    continue
                statements = _sql_strings(method, constants)
                if not statements:
                    continue
                arguments = method.args.args + method.args.kwonlyargs
                takes_customer = any(arg.arg == "customer_id" for arg in arguments)
                name = f"{path.stem}.{klass.name}.{method.name}"
                collected.append((name, statements, takes_customer))
    assert collected, "no SQL found: the collector is broken, not the code"
    return collected


# ------------------------------------------------- guard A: routes and CSRF


def test_every_mutating_route_validates_csrf() -> None:
    """A cookie-authenticated POST without a CSRF check is a CSRF hole."""
    offenders = [
        _identify(route)
        for route in _control_plane_routes() + _public_routes()
        if _methods(route) & MUTATING_METHODS
        and not _calls_any(route.endpoint, CSRF_HELPERS)
    ]
    assert offenders == [], (
        "these routes mutate state on a cookie-authenticated request without "
        f"validating CSRF: {offenders}"
    )


def test_every_control_plane_route_requires_an_operator() -> None:
    offenders = [
        _identify(route)
        for route in _control_plane_routes()
        if not _calls_any(route.endpoint, OPERATOR_HELPER)
        and not any(
            (method, route.path) in ANONYMOUS_BY_DESIGN for method in _methods(route)
        )
    ]
    assert offenders == [], (
        "these control-plane routes serve anyone with a cookie-free request; add "
        f"_require_operator or declare them in ANONYMOUS_BY_DESIGN: {offenders}"
    )


def test_the_anonymous_allowlist_still_matches_real_routes() -> None:
    """A stale exemption would silently excuse a route that no longer exists."""
    mounted = {
        (method, route.path)
        for route in _control_plane_routes()
        for method in _methods(route)
    }
    stale = sorted(str(entry) for entry in ANONYMOUS_BY_DESIGN if entry not in mounted)
    assert stale == [], f"ANONYMOUS_BY_DESIGN names routes that do not exist: {stale}"


def test_the_anonymous_routers_have_no_mutating_routes() -> None:
    """They are read-only; a POST there would need its own review."""
    mutating = [
        _identify(route)
        for route in _public_routes()
        if _methods(route) & MUTATING_METHODS
    ]
    assert mutating == []


def test_no_handler_derives_a_customer_from_the_request() -> None:
    """The session owns the customer (agents.md).

    A ``CustomerId`` built from a query parameter, form field, or header would let
    a caller pick whose data to read. The only construction in the web adapter
    is the one in ``current_customer``, which reads the signed session.

    ``routes`` is a package, one module per route group, so the AST walk below
    covers every ``*.py`` file in it rather than a single module.
    """
    offenders: list[str] = []
    resolver: ast.FunctionDef | None = None

    for path in sorted(ROUTES_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "current_customer":
                resolver = node

            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue

            # Names bound from the session, e.g.
            # ``customer = session_customer(request)``.
            from_session = {
                target.id
                for assignment in ast.walk(node)
                if isinstance(assignment, ast.Assign)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Name)
                and assignment.value.func.id == "session_customer"
                for target in assignment.targets
                if isinstance(target, ast.Name)
            }

            for call in ast.walk(node):
                if (
                    not isinstance(call, ast.Call)
                    or not isinstance(call.func, ast.Name)
                    or call.func.id != "CustomerId"
                ):
                    continue
                argument = call.args[0] if call.args else None
                built_from_session = (
                    isinstance(argument, ast.Name) and argument.id in from_session
                ) or (
                    isinstance(argument, ast.Call)
                    and isinstance(argument.func, ast.Name)
                    and argument.func.id == "session_customer"
                )
                if not built_from_session:
                    offenders.append(node.name)

    assert offenders == [], (
        "these handlers build a CustomerId from something other than the signed "
        f"session, which would let a caller choose whose data to touch: {offenders}"
    )

    assert resolver is not None, "current_customer resolver not found in routes/*.py"
    called = {
        call.func.id
        for call in ast.walk(resolver)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    }
    assert "session_customer" in called


# --------------------------------------------- guard B: customer-scoped SQL


def test_every_customer_scoped_query_filters_on_the_customer(
    queries: list[tuple[str, list[str], bool]],
) -> None:
    offenders: list[str] = []
    for name, statements, takes_customer in queries:
        if not takes_customer or name in UNSCOPED_BY_DESIGN:
            continue
        for statement in statements:
            # An INSERT writes the customer column rather than filtering on it.
            if _INSERT_STATEMENT.match(statement):
                continue
            if not _CUSTOMER_PREDICATE.search(statement):
                offenders.append(name)
                break

    assert offenders == [], (
        "these queries take a customer and then do not filter by it, which returns "
        f"or mutates another customer's rows: {offenders}"
    )


def test_no_query_touches_a_customer_table_without_a_customer_or_a_reason(
    queries: list[tuple[str, list[str], bool]],
) -> None:
    offenders: list[str] = []
    for name, statements, takes_customer in queries:
        if takes_customer or name in UNSCOPED_BY_DESIGN:
            continue
        for statement in statements:
            # An INSERT writes the customer onto the row it creates; it selects
            # nothing, so there is nothing for it to leak.
            if _INSERT_STATEMENT.match(statement):
                continue
            lowered = statement.lower()
            if any(table in lowered for table in CUSTOMER_SCOPED_TABLES):
                offenders.append(name)
                break

    assert offenders == [], (
        "these queries read or write a customer-scoped table without a customer; add "
        f"one or declare the query in UNSCOPED_BY_DESIGN with a reason: {offenders}"
    )


def test_the_unscoped_allowlist_still_matches_real_queries(
    queries: list[tuple[str, list[str], bool]],
) -> None:
    known = {name for name, _, _ in queries}
    stale = sorted(name for name in UNSCOPED_BY_DESIGN if name not in known)
    assert stale == [], f"UNSCOPED_BY_DESIGN names queries that do not exist: {stale}"


def test_the_collector_sees_the_queries_it_is_supposed_to_guard(
    queries: list[tuple[str, list[str], bool]],
) -> None:
    """A collector that quietly finds nothing would make every guard vacuous."""
    names = {name for name, _, _ in queries}
    for expected in (
        "accounts.AccountQueries.sessions_valid_from",
        "accounts.AccountQueries.mark_deleted",
        "accounts.AccountQueries.find_by_email",
    ):
        assert expected in names, f"the SQL collector missed {expected}"
