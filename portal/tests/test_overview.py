"""The signed-in home and the operator overview (E5).

A new address registers, lands on the quickstart, and shows up for staff.
Only the operator login sees other accounts.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator

import pytest

from stafett.adapters.email.local import MemoryEmailSender
from stafett.adapters.web.routes.account import DELIVER_IMAGE, ENQUEUE_IMAGE
from stafett.adapters.web.routes.overview import _cell
from stafett.app import Services, build_services
from tests.control import (
    FIRST_ADDRESS,
    SECOND_ADDRESS,
    control_client,
    log_in_as,
    log_in_with_password,
    login_settings,
)


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from login_settings(monkeypatch)


@pytest.fixture
def email() -> MemoryEmailSender:
    return MemoryEmailSender()


@pytest.fixture
def services(email: MemoryEmailSender) -> Services:
    return build_services(email=email)


def test_a_new_account_lands_on_the_quickstart_and_shows_up_for_staff(
    services: Services, email: MemoryEmailSender
) -> None:
    customer = control_client(services)
    log_in_as(customer, email, FIRST_ADDRESS)

    home = customer.get("/").text
    assert "Quickstart" in home
    assert f"{ENQUEUE_IMAGE} setup" in home
    assert ENQUEUE_IMAGE in home and DELIVER_IMAGE in home
    assert "STAFETT_ROLE" not in home
    assert "/enqueue" in home

    staff = log_in_with_password(control_client(services))
    overview = staff.get("/accounts")
    assert overview.status_code == 200
    assert FIRST_ADDRESS in overview.text


def test_staff_home_has_no_quickstart(services: Services) -> None:
    staff = log_in_with_password(control_client(services))

    home = staff.get("/").text

    assert "Quickstart" not in home
    assert 'href="/accounts"' in home


def test_a_customer_never_sees_other_accounts(
    services: Services, email: MemoryEmailSender
) -> None:
    other = control_client(services)
    log_in_as(other, email, SECOND_ADDRESS)
    customer = control_client(services)
    log_in_as(customer, email, FIRST_ADDRESS)

    assert customer.get("/accounts").status_code == 403
    assert customer.get("/accounts.csv").status_code == 403
    home = customer.get("/").text
    assert SECOND_ADDRESS not in home
    assert 'href="/accounts"' not in home


@pytest.mark.parametrize("path", ["/accounts", "/accounts.csv"])
def test_the_overview_needs_a_login(services: Services, path: str) -> None:
    response = control_client(services).get(path)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_the_csv_export_lists_every_account(
    services: Services, email: MemoryEmailSender
) -> None:
    for address in (FIRST_ADDRESS, SECOND_ADDRESS):
        log_in_as(control_client(services), email, address)
    staff = log_in_with_password(control_client(services))

    response = staff.get("/accounts.csv")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert {row["email"] for row in rows} == {FIRST_ADDRESS, SECOND_ADDRESS}
    assert all(row["customer_id"].startswith("cus_") for row in rows)


@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(A1)"])
def test_a_csv_cell_never_starts_a_formula(value: str) -> None:
    assert _cell(value) == "'" + value


def test_signup_says_what_is_stored(services: Services) -> None:
    body = control_client(services).get("/login").text

    assert "stores your email address" in body
