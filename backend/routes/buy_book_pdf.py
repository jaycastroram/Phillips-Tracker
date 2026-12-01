"""The Buy Book PDF download: admin-only, one render per request.

The route does three things in order - pick the period, take the derived item
order from the layer pass, render - and it never writes anything but one audit
row. All geometry lives in ``buy_book_pdf``; all image fetching in
``buy_book_images``, so a broken picture can never fail a download.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status

from buy_book_pdf import buy_book_filename, expected_page_count, render_buy_book_pdf
from buy_book_periods import catalog_item_ids, default_period_id, list_periods, period_by_id
from database import (
    DEFAULT_BUY_BOOK_LAYERS,
    apply_buy_book_layers,
    buy_book_pdf_rows,
    connect,
    execute,
    fetch_company_by_id,
    resolve_buy_book_cover,
    resolve_buy_book_period,
    buy_book_pdf_period_rows,
    resolve_scoped_company_id,
    row_value,
    survey_item_to_public,
    write_audit_log,
)
from models import BuyBookLayer, BuyBookPdfRequest
from routes.auth import get_current_user, require_admin

router = APIRouter(prefix="/api/admin", tags=["buy-book"])


MAX_PAGE_BREAK_LAYERS = 4


def _requested_layers(request: BuyBookPdfRequest) -> list[dict[str, Any]]:
    """The stack the request named, or the print page's own defaults.

    A repeat is refused rather than silently dropped: dropping it would change
    the book without telling the caller. An empty list is a real choice - one
    page, no headings - so it is kept.
    """
    if request.page_break_layers is None:
        return DEFAULT_BUY_BOOK_LAYERS
    if len(request.page_break_layers) > MAX_PAGE_BREAK_LAYERS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"A Buy Book has at most {MAX_PAGE_BREAK_LAYERS} layers.",
        )
    layers: list[dict[str, Any]] = []
    owner: dict[str, int] = {}
    for position, layer in enumerate(request.page_break_layers, start=1):
        if layer.field in owner:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"{layer.field} is already used in layer {owner[layer.field]}; a facet can only be used once.",
            )
        owner[layer.field] = position
        layers.append({"field": layer.field, "new_page": bool(layer.new_page)})
    return layers


def _export_period_cover(conn: Any, company_id: int, export_period: dict) -> dict:
    """A cover-shaped period for a buy-in period that lives only in the exports.

    The stored cover of a survey period with the same name is reused when one
    exists, so a book keeps the artwork someone set up for it; otherwise the
    default cover is built from the export's name and dates.
    """
    stored = execute(
        conn,
        """
        SELECT cover_json FROM survey_periods
        WHERE company_id = ? AND lower(name) = lower(?)
        ORDER BY id DESC LIMIT 1
        """,
        (company_id, str(export_period["name"])),
    ).fetchone()
    return {
        "name": str(export_period["name"]),
        "opens_at": export_period.get("starts_on", "") or "",
        "closes_at": export_period.get("ends_on", "") or "",
        "cover_json": row_value(stored, "cover_json", "") or "",
    }


@router.get("/buy-book/periods")
def list_buy_book_periods(
    company_id: int | None = Query(default=None),
    user: sqlite3.Row = Depends(get_current_user),
) -> dict:
    """The buy-in periods this company's PDF can be built from, newest first.

    Same periods and the same item counts the public print page shows, so the
    admin picker cannot name a book the reader's page would not draw.
    """
    company_id = resolve_scoped_company_id(user, company_id)
    with connect() as conn:
        company = fetch_company_by_id(conn, company_id)
        if company is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
        known = catalog_item_ids(conn, company_id)
    periods = list_periods(
        str(row_value(company, "name", "") or ""),
        str(row_value(company, "slug", "") or ""),
        known,
    )
    return {
        "periods": [
            {
                "id": period["id"],
                "name": period["name"],
                "starts_on": period.get("starts_on", ""),
                "ends_on": period.get("ends_on", ""),
                "item_count": period.get("item_count", 0),
            }
            for period in periods
        ],
        "selected_period_id": default_period_id(periods),
        "no_period_data": not periods,
    }


@router.post("/buy-book/pdf")
def create_buy_book_pdf(
    payload: BuyBookPdfRequest | None = Body(default=None),
    user: sqlite3.Row = Depends(require_admin),
) -> Response:
    """Render the Buy Book as a PDF for the current admin.

    A book is always named: a buy-in period from the exports (``buy_in_period``,
    the same period the print page reads), a stored period whose export
    membership exists, or an explicit selection. The whole catalog is not a
    book - a company can hold thousands of items - so a request naming none of
    them is refused rather than rendered unchunked.
    """
    request = payload or BuyBookPdfRequest()
    company_id = resolve_scoped_company_id(user, request.company_id)
    generated_at = datetime.now(UTC)
    # The cover's date is the admin's day, not UTC's: 8 PM in New York is still
    # today there, and the buyer only sees the paper. The filename keeps the
    # generation instant, so it stays unique to the render.
    admin_clock = generated_at + timedelta(minutes=request.tz_offset_minutes)

    with connect() as conn:
        company = fetch_company_by_id(conn, company_id)
        if company is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")

        export_period = None
        if str(request.buy_in_period or "").strip():
            export_period = period_by_id(
                str(request.buy_in_period),
                str(row_value(company, "name", "") or ""),
                str(row_value(company, "slug", "") or ""),
            )
            if export_period is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Period not found")

        if request.period_id is not None:
            # A stored period still supplies the cover when one is named.
            period = resolve_buy_book_period(conn, company_id, request.period_id)
        elif export_period is not None:
            # No stored period: label the book from the buy-in period itself,
            # reusing a stored cover when a period of the same name has one.
            period = _export_period_cover(conn, company_id, export_period)
        else:
            period = resolve_buy_book_period(conn, company_id, None)
        if period is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Period not found")

        if request.item_ids is not None:
            # An explicit list is the selection: an empty one is a refusal, not
            # a request for everything.
            rows = buy_book_pdf_rows(conn, company_id, request.item_ids)
        elif export_period is not None:
            # A period book is that period's items, the same membership the page
            # reads - not the whole catalog with a period name on the cover.
            rows = buy_book_pdf_period_rows(conn, company_id, str(export_period["id"]))
        elif request.period_id is not None:
            # A stored period has no membership of its own, so its name has to
            # find one in the exports. Keeping the whole catalog here is what
            # produced an unbounded book with a period's name on the cover.
            named = period_by_id(
                str(row_value(period, "name", "") or ""),
                str(row_value(company, "name", "") or ""),
                str(row_value(company, "slug", "") or ""),
            )
            if named is None or not named.get("item_count"):
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    "That period has no items in the exports; name a buy-in period or a selection.",
                )
            rows = buy_book_pdf_period_rows(conn, company_id, str(named["id"]))
        else:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Name a buy-in period (or a selection); the whole catalog is not a book.",
            )
        if not rows:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing selected")

        # Filter first, then run the derived pass on what is left: the book's
        # order and breaks are the stack this request names, or the print
        # page's defaults - never a saved admin layout, so the download cannot
        # diverge from the page a reader sees.
        layers = _requested_layers(request)
        items = [survey_item_to_public(row, surface="buy-book") for row in rows]
        book_items = apply_buy_book_layers(items, layers)
        cover = resolve_buy_book_cover(company, period, user, admin_clock)
        period_name = str(cover.get("period_name") or "")

    pdf_bytes = render_buy_book_pdf(items=book_items, cover=cover, generated_at=generated_at)
    filename = buy_book_filename(str(company["slug"]), period_name, generated_at)

    with connect() as conn:
        write_audit_log(
            conn,
            user,
            "buy_book_pdf",
            sheet="buy-book",
            after={
                "company": str(company["slug"]),
                "period": period_name,
                "items": len(book_items),
                "pages": expected_page_count(book_items),
                "filename": filename,
            },
            company_id=company_id,
        )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
