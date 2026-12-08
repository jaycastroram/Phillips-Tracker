"""Acceptance check for the Buy Book's item order.

The book used to order by the catalog record's account-wide ``sort_order``,
which interleaves brands. The owner's ruling is a buy-in line's own
Multi-Order Sort first, then the printed name — natural and size-aware, with
the unnumbered items last inside their brand block.

    python backend/scripts/check_buy_book_sort.py

What it proves:

1. the sort key itself: the size ladder (S, M, L, XL, 2XL, 3XL, 4XL), numbered
   items before unnumbered ones, blank names last, and the item-number/id
   tiebreaks
2. the shipped per-company item file carries the joined ``Multi-Order Sort``:
   546 of 555 rows have one and the nine Phillips misses stay blank
3. the real Phillips dataset still prints 63 items, brand-grouped, with each
   size ladder in order and the nine unnumbered items last in their block
4. the page payload and the server PDF hand back the identical sequence
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402
from buy_book_periods import REPO_ROOT  # noqa: E402
from buy_book_sort import book_sort_key, sort_book_items  # noqa: E402
from config import ADMIN_EMAIL, ADMIN_PASSWORD, IS_POSTGRES  # noqa: E402
from database import (  # noqa: E402
    DEFAULT_BUY_BOOK_LAYERS,
    apply_buy_book_layers,
    connect,
    execute,
    fetch_company_by_slug,
    hash_password,
)
from init_db import init_db  # noqa: E402
from routes import buy_book_pdf as pdf_route  # noqa: E402

FAILURES: list[str] = []
SLUG = "check-sort"
NAME = "Phillips"
ADMIN_EMAIL = "sort@check-sort.example"
PASSWORD = "BuyBook123"
PERIOD_ID = "SORT-CHECK-P"
PERIOD_NAME = "Sort Check Buy"
DATE = "20261208"
SHIPPED = REPO_ROOT / "data" / "exports" / "items" / f"{DATE}-per-company-items.csv"

# The Phillips book's expected sequence, brand block by brand block. Numbered
# items keep their Multi-Order Sort; the nine with no buy-in line follow by
# name, and every T-shirt block is S..4XL rather than alphabetical.
PHILLIPS_ORDER = [
    "Phillips - Kamora 3 Shelf Corrugate Display",
    "Phillips - Kamora Bar Mats",
    "Phillips - Kamora Button Up S",
    "Phillips - Kamora Button Up M",
    "Phillips - Kamora Button Up L",
    "Phillips - Kamora Button Up XL",
    "Phillips - Kamora Button Up 2XL",
    "Phillips - Kamora Button Up 3XL",
    "Phillips - Kamora Button Up 4XL",
    "Phillips - Kamora Cocktail Shaker",
    "Phillips - Kamora Hat",
    "Phillips - Kamora Bottle Lapel Pin - 25pk",
    "Phillips - Kamora Rail Mats",
    "Phillips - Kamora Sunglasses 25pk",
    "Phillips - Kamora T-Shirt S",
    "Phillips - Kamora T-Shirt M",
    "Phillips - Kamora T-Shirt L",
    "Phillips - Kamora T-Shirt XL",
    "Phillips - Kamora T-Shirt 2XL",
    "Phillips - Kamora T-Shirt 3XL",
    "Phillips - Kamora T-Shirt 4XL",
    "Phillips - Kamora Tin Tacker",
    "Phillips - Leroux Bottle Opener Keychain",
    "Phillips - Leroux Hat",
    "Phillips - Leroux Hitch Hiker Shot Glass 50pk",
    "Phillips - Leroux Tin Tacker",
    "Phillips - Leroux T-Shirt S",
    "Phillips - Leroux T-Shirt M",
    "Phillips - Leroux T-Shirt L",
    "Phillips - Leroux T-Shirt XL",
    "Phillips - Leroux T-Shirt 2XL",
    "Phillips - Leroux T-Shirt 3XL",
    "Phillips - Leroux T-Shirt 4XL",
    "Phillips - Prairie Bar Mat",
    "Phillips - Prairie Bottle Charms 25pk",
    "Phillips - Prairie Coasters 50pk",
    "Phillips - Prairie Cocktail Picks 100pk",
    "Phillips - Prairie Custom Matches 25pk",
    "Phillips - Prairie Garnish Tray",
    "Phillips - Prairie Hat",
    "Phillips - Prairie Mule Mugs - 4pk",
    "Phillips - Prairie Napkin Caddy",
    "Phillips - Prairie Rail Mat",
    "Phillips - Prairie T-Shirt S",
    "Phillips - Prairie T-Shirt M",
    "Phillips - Prairie T-Shirt L",
    "Phillips - Prairie T-Shirt XL",
    "Phillips - Prairie T-Shirt 2XL",
    "Phillips - Prairie T-Shirt 3XL",
    "Phillips - Prairie T-Shirt 4XL",
    "Phillips - Prairie Tin Tacker",
    "Phillips - Prairie Bar Spoon",
    "Phillips - SixSip 5 Shelf Sintra Display",
    "Phillips - SixSip Bollard Covers",
    "Phillips - SixSip Cooler Door Decal",
    "Phillips - SixSip Cooler Suction Rack",
    "Phillips - UV 50mL 10-pack Pez Dispenser Display - Vodka",
    "Phillips - UV 50mL Acrylic Counter Rack - Vodka",
    "Phillips - UV Bomb Cups 50pk",
    "Phillips - UV Crush Buckets 12pk",
    "Phillips - UV Fishbowl",
    "Phillips - UV 50mL Acrylic Counter Rack - Malt",
    "Phillips - UV 50mL 10-pack Pez Dispenser Display - Malt",
]
BLANK_PHILLIPS_IDS = {
    "3184_69876Z-1", "3184_69876Z-2", "3184_69876Z-3", "3184_69876Z-4",
    "3184_69876Z-5", "3184_69876Z-6", "3184_69876Z-7",
    "3184_69880", "3184_69963-MALT",
}

# The payload/PDF fixture. Each brand block is a numbered item or two, then the
# unnumbered ones by name; the two Beta glasses tie on name and break on item
# number, and the blank names land last in Delta and Gamma.
FIXTURE = [
    # name, multi-order sort, item id, brand; a blank name has no item number
    ("Alpha Tee S", "10", "A-1", "Alpha"),
    ("Alpha Tee M", "20", "A-2", "Alpha"),
    ("Alpha Tee XL", "30", "A-3", "Alpha"),
    ("Alpha Glass", "", "A-4", "Alpha"),
    ("Alpha Tee L", "", "A-5", "Alpha"),
    ("Beta Glass", "", "B-2", "Beta"),
    ("Beta Glass", "", "B-1", "Beta"),
    ("Beta Mat", "50", "B-3", "Beta"),
    ("Delta Mat", "60", "D-1", "Delta"),
    ("", "", "D-2", "Delta"),
    ("Gamma Sign", "", "G-2", "Gamma"),
    ("Gamma Sign", "", "G-1", "Gamma"),
]
FIXTURE_ORDER = [
    ("Alpha Tee S", "A-1"),
    ("Alpha Tee M", "A-2"),
    ("Alpha Tee XL", "A-3"),
    ("Alpha Glass", "A-4"),
    ("Alpha Tee L", "A-5"),
    ("Beta Mat", "B-3"),
    ("Beta Glass", "B-1"),
    ("Beta Glass", "B-2"),
    ("Delta Mat", "D-1"),
    ("", ""),
    ("Gamma Sign", "G-1"),
    ("Gamma Sign", "G-2"),
]


def check(label: str, passed: bool, detail: Any = "") -> bool:
    print(f"  {'PASS' if passed else 'FAIL'}  {label}" + (f"  [{detail}]" if detail and not passed else ""))
    if not passed:
        FAILURES.append(label)
    return passed


def item(name: str, number: str = "", order: str = "", row_id: int = 0, brand: str = "") -> dict:
    return {
        "id": row_id,
        "item_name": name,
        "netsuite_item_number": number,
        "multi_order_sort": order,
        "brand": brand,
    }


def names(items: list[dict]) -> list[str]:
    return [str(entry.get("item_name") or "") for entry in items]


def pairs(items: list[dict]) -> list[tuple[str, str]]:
    return [(str(entry.get("item_name") or ""), str(entry.get("netsuite_item_number") or "")) for entry in items]


def insert(conn, sql: str, params: tuple) -> int:
    if IS_POSTGRES:
        row = execute(conn, sql + " RETURNING id", params).fetchone()
        return int(row["id"])
    return int(execute(conn, sql, params).lastrowid)


def purge(conn, company_id: int | None) -> None:
    if company_id is not None:
        execute(conn, "DELETE FROM survey_items WHERE company_id = ?", (company_id,))
        execute(conn, "DELETE FROM survey_periods WHERE company_id = ?", (company_id,))
        execute(conn, "DELETE FROM companies WHERE id = ?", (company_id,))
    execute(conn, "DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE email = ?)", (ADMIN_EMAIL,))
    execute(conn, "DELETE FROM users WHERE email = ?", (ADMIN_EMAIL,))


def write_exports(folder: Path) -> None:
    (folder / "periods").mkdir(parents=True, exist_ok=True)
    (folder / "items").mkdir(parents=True, exist_ok=True)
    with (folder / "periods" / f"{DATE}-check.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Internal ID", "Name", "Company", "End Date"])
        writer.writerow([PERIOD_ID, PERIOD_NAME, NAME, "2026-12-31"])
    with (folder / "items" / f"{DATE}-check.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Item ID", "Buy-In Period", "Company", "Name", "Multi-Order Sort"])
        for name, order, number, _brand in FIXTURE:
            writer.writerow([number, PERIOD_ID, NAME, name, order])


def main() -> None:
    print(f"Backend: {'Postgres' if IS_POSTGRES else 'SQLite'}")
    init_db()

    print("\n1. The sort key")
    ladder = [item(f"Event Tee {size}") for size in ("S", "M", "L", "XL", "2XL", "3XL", "4XL")]
    shuffled = [ladder[index] for index in (6, 0, 4, 1, 5, 2, 3)]
    check("the size ladder reads S, M, L, XL, 2XL, 3XL, 4XL",
          names(sort_book_items(shuffled)) == names(ladder), names(sort_book_items(shuffled)))
    check("punctuation and case do not reorder a name",
          names(sort_book_items([item("Event-Tee 2XL"), item("event tee xl")])) ==
          ["event tee xl", "Event-Tee 2XL"],
          names(sort_book_items([item("Event-Tee 2XL"), item("event tee xl")])))
    numbered = [item("Zed Glass", order="2"), item("Alpha Mat", order="1"),
                item("Beta Glass", number="B-1"), item("Beta Glass", number="B-2")]
    check("a Multi-Order Sort comes first, ascending, before every unnumbered item",
          names(sort_book_items(numbered)) == ["Alpha Mat", "Zed Glass", "Beta Glass", "Beta Glass"],
          names(sort_book_items(numbered)))
    ties = [item("Tie Name", number="999", row_id=1), item("Tie Name", number="1000", row_id=2),
            item("Tie Name", number="999", row_id=3)]
    check("a name tie breaks on the item number, then the row id",
          [entry["id"] for entry in sort_book_items(ties)] == [1, 3, 2],
          [entry["id"] for entry in sort_book_items(ties)])
    blanks = [item("", row_id=9), item("Zed", row_id=8), item("", row_id=7)]
    check("a blank printed name sorts last",
          [entry["id"] for entry in sort_book_items(blanks)] == [8, 7, 9],
          [entry["id"] for entry in sort_book_items(blanks)])
    check("sort_order and buy_book_sort_order are never read",
          book_sort_key(item("Zed", order="")) == book_sort_key({**item("Zed", order=""), "sort_order": 1,
                                                                 "buy_book_sort_order": 1}),
          "a catalog sort changed the key")

    print("\n2. The shipped file carries the joined Multi-Order Sort")
    if not SHIPPED.is_file():
        raise SystemExit(f"missing {SHIPPED}")
    with SHIPPED.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    check("a Multi-Order Sort column exists", "Multi-Order Sort" in rows[0], sorted(rows[0])[-2:])
    check("555 item rows", len(rows) == 555, len(rows))
    filled = [row for row in rows if str(row["Multi-Order Sort"]).strip()]
    blank_ids = {row["Item ID"].upper() for row in rows if not str(row["Multi-Order Sort"]).strip()}
    check("546 rows joined a number", len(filled) == 546, len(filled))
    check("the nine unjoined rows are the kept blanks", blank_ids == BLANK_PHILLIPS_IDS, sorted(blank_ids))
    by_company: dict[str, int] = {}
    by_period: dict[str, int] = {}
    for row in rows:
        by_company[row["Company"]] = by_company.get(row["Company"], 0) + 1
        by_period[row["Buy-In Period"]] = by_period.get(row["Buy-In Period"], 0) + 1
    check("every storefront keeps its count",
          by_company == {"Infinium Spirits": 252, "good2grow": 192, "Phillips": 63,
                         "Freixenet Mionetto USA Inc.": 48},
          by_company)
    check("Infinium still prints 85/82/85", sorted(
        count for period, count in by_period.items() if "Infinium" in period) == [82, 85, 85], by_period)
    check("FXM still prints 48", by_period.get("2026-FXM Buy T227 (10/19-10/30)") == 48, by_period)
    check("good2grow still prints 192",
          by_period.get("2026-G2G Buy 2027 Apparel (12/7-12/18)") == 192, by_period)

    print("\n3. The real Phillips book keeps 63 items, grouped by brand")
    phillips = [
        item(row["Name"], number=row["Item ID"], order=row["Multi-Order Sort"],
             row_id=index, brand=row["Brand"])
        for index, row in enumerate(rows, start=1) if row["Company"] == "Phillips"
    ]
    grouped = apply_buy_book_layers(phillips, DEFAULT_BUY_BOOK_LAYERS)
    check("63 items, none dropped", len(grouped) == 63, len(grouped))
    check("the brand blocks and their ladders are in order", names(grouped) == PHILLIPS_ORDER,
          [pair for pair in zip(names(grouped), PHILLIPS_ORDER) if pair[0] != pair[1]][:3])
    blocks: dict[str, list[dict]] = {}
    for entry in grouped:
        blocks.setdefault(str(entry.get("brand") or ""), []).append(entry)
    check("within every brand, the numbered items come before the unnumbered ones",
          all([bool(entry["multi_order_sort"]) for entry in block] ==
              sorted([bool(entry["multi_order_sort"]) for entry in block], reverse=True)
              for block in blocks.values()),
          {brand: [bool(entry["multi_order_sort"]) for entry in block] for brand, block in blocks.items()})
    check("the nine unnumbered items are still all there",
          sum(1 for entry in phillips if not str(entry["multi_order_sort"]).strip()) == 9,
          sum(1 for entry in phillips if not str(entry["multi_order_sort"]).strip()))

    print("\n4. The page payload and the server PDF agree")
    temp = Path(tempfile.mkdtemp(prefix="sb-sort-exports-"))
    previous = os.environ.get("SMARTBUY_EXPORTS_DIR")
    company_id: int | None = None
    captured: dict[str, Any] = {}

    def stub_render(**kwargs):
        captured["items"] = kwargs["items"]
        return b"%PDF-1.4\n%stub\n"

    original_render = pdf_route.render_buy_book_pdf
    pdf_route.render_buy_book_pdf = stub_render
    try:
        write_exports(temp)
        os.environ["SMARTBUY_EXPORTS_DIR"] = str(temp)
        with connect() as conn:
            existing = fetch_company_by_slug(conn, SLUG)
            if existing is not None:
                purge(conn, int(existing["id"]))
            company_id = insert(
                conn,
                "INSERT INTO companies (slug, name, is_active) VALUES (?, ?, ?)",
                (SLUG, NAME, True),
            )
            for name, order, item_id, brand in FIXTURE:
                # A blank-named item carries no item number, only its catalog
                # id, so the printed name really is blank.
                number = item_id if name else ""
                internal = "" if name else item_id
                execute(
                    conn,
                    """
                    INSERT INTO survey_items (
                        company_id, item_name, brand, channel, product_type, key_program,
                        item_description, uom, price, image_url, netsuite_item_number,
                        netsuite_item_id, is_active, in_survey, in_buy_book
                    ) VALUES (?, ?, ?, 'On Premise', 'Glassware', '', '', '', '', '', ?, ?, ?, ?, ?)
                    """,
                    (company_id, name, brand, number, internal, True, 1, 1),
                )
            insert(
                conn,
                "INSERT INTO users (email, name, password_hash, role, is_active, company_id)"
                " VALUES (?, ?, ?, 'admin', ?, ?)",
                (ADMIN_EMAIL, "Sort Check", hash_password(PASSWORD), True, company_id),
            )

        client = TestClient(app)
        book = client.get(f"/api/public/{SLUG}/survey-items", params={"surface": "buy-book"})
        check("the page payload answers 200", book.status_code == 200, book.status_code)
        payload = book.json() if book.status_code == 200 else {}
        payload_pairs = pairs(payload.get("items") or [])
        check("the page orders brand blocks, then numbers, then names", payload_pairs == FIXTURE_ORDER,
              payload_pairs)

        login = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
        check("the check admin logs in", login.status_code == 200, login.status_code)
        headers = {"Authorization": f"Bearer {login.json()['token']}"} if login.status_code == 200 else {}
        pdf = client.post("/api/admin/buy-book/pdf", headers=headers,
                          json={"company_id": company_id, "buy_in_period": PERIOD_ID})
        check("the PDF route answers 200", pdf.status_code == 200, (pdf.status_code, pdf.text[:120]))
        pdf_pairs = pairs(captured.get("items") or [])
        check("the PDF renders the identical sequence", pdf_pairs == payload_pairs, pdf_pairs)
    finally:
        pdf_route.render_buy_book_pdf = original_render
        if previous is None:
            os.environ.pop("SMARTBUY_EXPORTS_DIR", None)
        else:
            os.environ["SMARTBUY_EXPORTS_DIR"] = previous
        with connect() as conn:
            purge(conn, company_id)
        import shutil

        shutil.rmtree(temp, ignore_errors=True)

    print("\n" + ("ALL CHECKS PASSED" if not FAILURES else f"FAILED ({len(FAILURES)}): " + "; ".join(FAILURES)))
    if FAILURES:
        sys.exit(1)


if __name__ == "__main__":
    main()
