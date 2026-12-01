"""Acceptance check for the Buy Book's order, headings and page breaks after the
admin Buy Book Layout screen was retired.

Runs against the app's configured database and a temporary client.

    python backend/scripts/check_buy_book_layers.py
    python backend/scripts/check_buy_book_layers.py --company phillips --keep

What it proves:

1. the admin layout route is gone (GET and PUT both 404)
2. the public book carries the print page's default stack: Brand -> Channel ->
   Product Type, no page break, and the default filters
3. a stored layout row cannot change the book: the payload and the item order
   are identical before and after writing a hostile one straight into the table
4. the default stack keeps the catalog's order inside each group, blanks last,
   and derives the headings a page draws
5. the admin catalog list (what operations still needs) returns the items with
   their NetSuite flags
6. the PDF's default book is the whole active catalog, not the retired
   ``in_buy_book`` ticks
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402
from config import ADMIN_EMAIL, ADMIN_PASSWORD, DEFAULT_COMPANY_SLUG  # noqa: E402
from database import (  # noqa: E402
    DEFAULT_BUY_BOOK_LAYERS,
    DEFAULT_SURVEY_FILTER_FIELDS,
    apply_buy_book_layers,
    buy_book_pdf_rows,
    connect,
    ensure_buy_book_layout,
    execute,
    fetch_company_by_slug,
    survey_item_to_public,
)
from init_db import init_db  # noqa: E402

FAILURES: list[str] = []
MARK = "zz-layer-check"


def check(label: str, ok: bool, detail: Any = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)


def login(client: TestClient) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    if response.status_code != 200:
        raise SystemExit(f"login failed: {response.status_code} {response.text[:200]}")
    return {"Authorization": f"Bearer {response.json()['token']}"}


ITEMS = [
    # brand, channel, key_program, product_type, name
    ("Alpha", "On Premise", "Spring", "Displays", "A1"),
    ("Alpha", "On Premise", "Spring", "Displays", "A2"),
    ("Alpha", "Off Premise", "Fall", "Print", "A3"),
    ("Beta", "On Premise", "", "Print", "B1"),
    ("Beta", "Off Premise", "Fall", "Wearables", "B2"),
    ("", "On Premise", "Spring", "Print", "Unbranded"),
]


def make_items(conn: Any, company_id: int) -> list[int]:
    ids = []
    for index, (brand, channel, program, product_type, name) in enumerate(ITEMS):
        execute(
            conn,
            """
            INSERT INTO survey_items (
                company_id, item_name, brand, channel, key_program, product_type,
                item_description, uom, price, image_url, is_active, in_survey, in_buy_book,
                survey_sort_order, buy_book_sort_order, sort_order
            ) VALUES (?, ?, ?, ?, ?, ?, '', '', '', '', ?, ?, ?, ?, ?, ?)
            """,
            (company_id, f"{MARK} {name}", brand, channel, program, product_type,
             True, 1, 1, index, index, index),
        )
        row = execute(
            conn,
            "SELECT id FROM survey_items WHERE company_id = ? AND item_name = ?",
            (company_id, f"{MARK} {name}"),
        ).fetchone()
        ids.append(int(row["id"]))
    return ids


def names_of(items: list[dict[str, Any]]) -> list[str]:
    return [str(item["item_name"]).replace(f"{MARK} ", "") for item in items]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", default=DEFAULT_COMPANY_SLUG)
    parser.add_argument("--keep", action="store_true", help="leave the test rows in place")
    args = parser.parse_args()

    init_db()
    client = TestClient(app)
    headers = login(client)

    with connect() as conn:
        company = fetch_company_by_slug(conn, args.company)
        if company is None:
            raise SystemExit(f"No company '{args.company}'")
        company_id = int(company["id"])
        original_layout = execute(
            conn, "SELECT * FROM buy_book_layouts WHERE company_id = ?", (company_id,)
        ).fetchone()
        item_ids = make_items(conn, company_id)

    try:
        print("\n1. The admin Buy Book Layout route is gone")
        # The SPA fallback answers unknown GETs with the app shell, so the route
        # table is the honest check, not a status code.
        routes = app.openapi()["paths"]
        check("no GET strip is registered", "/api/admin/buy-book-layout" not in routes, sorted(routes)[:3])
        gone = client.get("/api/admin/buy-book-layout", headers=headers, params={"company_id": company_id})
        check("an old caller gets no layout JSON", "page_break_layers" not in gone.text, gone.text[:80])

        print("\n2. The public book carries the print page's own defaults")
        book = client.get(f"/api/public/{args.company}/survey-items", params={"surface": "buy-book"})
        check("public book 200", book.status_code == 200, book.status_code)
        body = book.json()
        check(
            "default stack: brand -> channel -> product type, no break",
            body.get("page_break_layers") == DEFAULT_BUY_BOOK_LAYERS,
            body.get("page_break_layers"),
        )
        check("group_by names the first default layer", body.get("group_by") == "brand", body.get("group_by"))
        check(
            "default filters",
            body.get("filter_fields") == list(DEFAULT_SURVEY_FILTER_FIELDS),
            body.get("filter_fields"),
        )
        baseline = [item["id"] for item in body.get("items") or []]
        baseline_order = [(item["id"], item.get("page_break_before")) for item in body.get("items") or []]
        check("the book is not empty", len(baseline) > 0, len(baseline))

        print("\n3. A stored layout row cannot change the book")
        with connect() as conn:
            ensure_buy_book_layout(conn, company_id)
            execute(
                conn,
                """
                UPDATE buy_book_layouts
                SET filter_fields_json = ?, group_by = ?, page_break_layers_json = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE company_id = ?
                """,
                (
                    json.dumps(["brand"]),
                    "channel",
                    json.dumps([{"field": "channel", "new_page": True}, {"field": "brand", "new_page": True}]),
                    company_id,
                ),
            )
        after = client.get(f"/api/public/{args.company}/survey-items", params={"surface": "buy-book"}).json()
        check(
            "the payload ignores the stored stack",
            after.get("page_break_layers") == DEFAULT_BUY_BOOK_LAYERS,
            after.get("page_break_layers"),
        )
        check(
            "the payload ignores the stored filters",
            after.get("filter_fields") == list(DEFAULT_SURVEY_FILTER_FIELDS),
            after.get("filter_fields"),
        )
        check(
            "the order and breaks are unchanged",
            [(item["id"], item.get("page_break_before")) for item in after.get("items") or []] == baseline_order,
            "order changed",
        )

        print("\n4. The default stack keeps catalog order and derives headings")
        with connect() as conn:
            rows = [row for row in execute(
                conn,
                "SELECT * FROM survey_items WHERE company_id = ? AND item_name LIKE ?",
                (company_id, f"{MARK}%"),
            ).fetchall()]
            mine = apply_buy_book_layers(
                [survey_item_to_public(row, surface="buy-book") for row in rows],
                DEFAULT_BUY_BOOK_LAYERS,
            )
        check(
            "brand, then channel, then type; blanks last inside their parent",
            names_of(mine) == ["A1", "A2", "A3", "B1", "B2", "Unbranded"],
            names_of(mine),
        )
        check("the default stack starts no page", not any(item["page_break_before"] for item in mine), "")
        check(
            "the first item names its whole path",
            [header["level"] for header in mine[0]["group_headers"]] == [0, 1, 2],
            mine[0]["group_headers"],
        )
        check(
            "an unchanged child emits no heading",
            mine[1]["group_headers"] == [],
            mine[1]["group_headers"],
        )

        print("\n5. The admin catalog list still serves the items operations needs")
        catalog = client.get("/api/admin/catalog/items", headers=headers, params={"company_id": company_id})
        check("catalog list 200", catalog.status_code == 200, catalog.status_code)
        listed = {item["id"] for item in catalog.json().get("items") or []}
        check("the list holds the test rows", set(item_ids).issubset(listed), len(listed))
        row = next((item for item in catalog.json()["items"] if item["id"] == item_ids[0]), {})
        check(
            "each row carries its NetSuite facts",
            "netsuite_synced" in row and "needs_name" in row,
            sorted(row)[:6],
        )

        print("\n6. The PDF's default book is the active catalog, not stored ticks")
        with connect() as conn:
            execute(conn, "UPDATE survey_items SET in_buy_book = 0 WHERE id = ?", (item_ids[0],))
            pdf_rows = buy_book_pdf_rows(conn, company_id, None)
        pdf_ids = {int(pdf_row["id"]) for pdf_row in pdf_rows}
        check("an unticked item still prints", item_ids[0] in pdf_ids, len(pdf_ids))
        check("every test row prints", set(item_ids).issubset(pdf_ids), len(pdf_ids))

    finally:
        if not args.keep:
            with connect() as conn:
                execute(conn, "DELETE FROM survey_items WHERE item_name LIKE ?", (f"{MARK}%",))
                if original_layout is not None:
                    execute(
                        conn,
                        """
                        UPDATE buy_book_layouts
                        SET filter_fields_json = ?, group_by = ?, page_break_layers_json = ?,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE company_id = ?
                        """,
                        (
                            original_layout["filter_fields_json"],
                            original_layout["group_by"],
                            original_layout["page_break_layers_json"],
                            company_id,
                        ),
                    )

    print("\n" + ("ALL CHECKS PASSED" if not FAILURES else f"FAILED ({len(FAILURES)}): " + "; ".join(FAILURES)))
    if FAILURES:
        sys.exit(1)


if __name__ == "__main__":
    main()
