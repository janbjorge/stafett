"""A forged or missing CSRF token is refused, and nothing changes (ADR 0008).

``test_security_invariants`` proves every mutating route calls the check;
this proves the check refuses. Without it, a check that always passes would
satisfy the invariant.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from stafett.adapters.email.local import MemoryEmailSender
from tests.control import (
    FIRST_ADDRESS,
    client,
    csrf_from,
    log_in_as,
    log_in_with_password,
    login_settings,
)

FORGED = {"missing": None, "empty": "", "wrong": "not-the-session-token"}


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from login_settings(monkeypatch)


def post_status(
    session: TestClient, path: str, data: dict[str, str], csrf: str | None
) -> int:
    if csrf is not None:
        data = {**data, "csrf": csrf}
    return session.post(path, data=data).status_code


@pytest.mark.parametrize("csrf", FORGED.values(), ids=FORGED.keys())
def test_logout_refuses_a_forged_token(csrf: str | None) -> None:
    session = log_in_with_password(client())

    assert post_status(session, "/logout", {}, csrf) == 403
    assert session.get("/").status_code == 200


@pytest.mark.parametrize("csrf", FORGED.values(), ids=FORGED.keys())
def test_deleting_the_account_refuses_a_forged_token(csrf: str | None) -> None:
    email = MemoryEmailSender()
    session = client(email=email)
    log_in_as(session, email, FIRST_ADDRESS)

    data = {"confirm_email": FIRST_ADDRESS}
    assert post_status(session, "/profile/delete", data, csrf) == 403
    assert session.get("/").status_code == 200


@pytest.mark.parametrize("csrf", FORGED.values(), ids=FORGED.keys())
def test_impersonating_refuses_a_forged_token(csrf: str | None) -> None:
    session = log_in_with_password(client())
    before = session.get("/profile").text

    data = {"email": FIRST_ADDRESS}
    assert post_status(session, "/impersonate", data, csrf) == 403
    assert session.get("/profile").text == before


def test_the_real_token_still_works() -> None:
    session = log_in_with_password(client())
    csrf = csrf_from(session.get("/").text)

    assert session.post("/logout", data={"csrf": csrf}).status_code == 303
    assert session.get("/").status_code == 303
