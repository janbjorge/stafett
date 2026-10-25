"""The operator overview: who has registered. Staff only (ADR 0008)."""

from __future__ import annotations

import csv
import io

from fastapi import Request
from fastapi.responses import Response

from stafett.adapters.web.middleware import no_store
from stafett.adapters.web.routes._shared import (
    ControlPlaneDependency,
    _render,
    _require_staff,
    router,
)
from stafett.domain.accounts import Account


@router.get("/accounts")
async def accounts_page(request: Request, plane: ControlPlaneDependency) -> Response:
    _require_staff(request)
    accounts = await plane.accounts.list_accounts()
    return no_store(
        await _render(
            request,
            "accounts.html",
            active="accounts",
            page_title="Accounts",
            accounts=accounts,
            active_count=sum(1 for a in accounts if a.deleted_at is None),
        )
    )


@router.get("/accounts.csv")
async def accounts_csv(request: Request, plane: ControlPlaneDependency) -> Response:
    _require_staff(request)
    accounts = await plane.accounts.list_accounts()
    return no_store(
        Response(
            _csv(accounts),
            media_type="text/csv; charset=utf-8",
            headers={"content-disposition": 'attachment; filename="accounts.csv"'},
        )
    )


def _csv(accounts: list[Account]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        ["email", "customer_id", "signed_up_at", "last_login_at", "deleted_at"]
    )
    for account in accounts:
        writer.writerow(
            [
                _cell(str(account.email)),
                str(account.customer_id),
                account.created_at.isoformat(),
                account.last_login_at.isoformat() if account.last_login_at else "",
                account.deleted_at.isoformat() if account.deleted_at else "",
            ]
        )
    return out.getvalue()


def _cell(value: str) -> str:
    # A cell starting with = + - @ runs as a formula when the export is opened
    # in a spreadsheet (CSV injection); an email address is user input.
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value
