"""Seed a throwaway database for the buy book review build.

The catalog is the real Phillips buy-in data: one row per item of
``2026-Phillips Buy H127 (9/28-10/4)`` with the name, brand, channel, product
type, key program and price from the full buy-in export, and the item picture
downloaded from the Phillips catalog to ``frontend/public/demo-items``.

Nothing here touches production: ``SMARTBUY_DB_PATH`` points the app at a
scratch SQLite file, and the script refuses to run without one.

    SMARTBUY_DB_PATH=/path/review.db python backend/scripts/seed_buy_book_review.py \
        --catalog /path/BuyInItemExport...csv
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

if not os.environ.get("SMARTBUY_DB_PATH"):
    raise SystemExit("Set SMARTBUY_DB_PATH to a scratch database path first.")

BACKEND = Path(__file__).resolve().parents[1]
sys.path.append(str(BACKEND))

from buy_book_periods import latest_csv  # noqa: E402
from config import DB_PATH  # noqa: E402
from database import connect, execute, fetch_company_by_slug  # noqa: E402
from init_db import init_db  # noqa: E402

PERIOD = "2026-Phillips Buy H127 (9/28-10/4)"
IMAGES_DIR = BACKEND.parent / "frontend" / "public" / "demo-items"


def read_period_columns() -> tuple[dict[str, str], dict[str, str]]:
    """The period export's own name and description per item.

    ``Name`` is the printed title ("Phillips - Kamora Bar Mat"); ``Description``
    is the long spec text. The item list was the only place the name lived
    before, so an export without a ``Name`` column leaves it empty and the
    catalog's name is used instead.
    """
    names: dict[str, str] = {}
    descriptions: dict[str, str] = {}
    # The dataset holds every storefront now; the period name picks Phillips's
    # rows, so the file's own name does not matter.
    items_csv = latest_csv("items")
    if items_csv is None:
        raise SystemExit("No items export under data/exports/items to seed from.")
    with items_csv.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row.get("Buy-In Period") != PERIOD:
                continue
            name = " ".join(str(row.get("Name") or "").split())
            if name:
                names.setdefault(row["Item ID"], name)
            text = " ".join(str(row.get("Description") or "").split())
            if text:
                descriptions.setdefault(row["Item ID"], text)
    return names, descriptions


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--catalog",
        default=str(Path(__file__).resolve().parents[1] / "data" / "phillips-buy-in-export.csv"),
        help="Full buy-in export with facets (defaults to the copy shipped in backend/data)",
    )
    args = parser.parse_args()

    catalog_path = Path(args.catalog)
    with catalog_path.open(newline="", encoding="utf-8-sig") as handle:
        rows = [row for row in csv.DictReader(handle) if row.get("Buy-In Period") == PERIOD]
    unique: dict[str, dict[str, str]] = {}
    for row in rows:
        unique.setdefault(row["Item ID"], row)
    names, descriptions = read_period_columns()

    if DB_PATH.exists():
        DB_PATH.unlink()
    init_db()

    with connect() as conn:
        company = fetch_company_by_slug(conn, "phillips")
        if company is None:
            raise SystemExit("The Phillips company row is missing; init_db did not seed it.")
        company_id = int(company["id"])
        execute(
            conn,
            "UPDATE companies SET logo_url = ?, banner_url = '' WHERE id = ?",
            ("/phillips-logo.png", company_id),
        )
        # The seeded demo catalog is not this book's data: replace it with the period's items.
        execute(conn, "DELETE FROM survey_items WHERE company_id = ?", (company_id,))
        execute(conn, "DELETE FROM netsuite_item_images WHERE company_id = ?", (company_id,))

        with_images = 0
        for index, (sku, row) in enumerate(unique.items()):
            image_file = IMAGES_DIR / f"{sku}.jpg"
            image_url = f"/demo-items/{sku}.jpg" if image_file.exists() else ""
            with_images += 1 if image_url else 0
            catalog_name = " ".join((row.get("Buy In Item Description") or "").split())
            name = names.get(sku) or catalog_name or sku
            description = descriptions.get(sku, "")
            fields = (
                name,
                row.get("Brand Facet") or "",
                row.get("Channel Facet") or "",
                row.get("Product Type Facet") or "",
                row.get("Key Program Facet") or "",
                description,
                row.get("Buy In Item Price") or "",
                image_url,
                index * 10,
                row.get("Internal ID") or "",
                sku,
            )
            item_id = execute(
                conn,
                """
                INSERT INTO survey_items (
                    company_id, item_name, brand, channel, product_type, key_program,
                    item_description, price, image_url, sort_order,
                    netsuite_item_id, netsuite_item_number,
                    in_survey, in_buy_book, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, 1)
                """,
                (company_id, *fields),
            ).lastrowid
            if image_url:
                execute(
                    conn,
                    """
                    INSERT INTO netsuite_item_images (
                        company_id, internal_id, media_file, image_url, item_name, source
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        company_id,
                        row.get("Internal ID") or sku,
                        f"{sku}_1.jpg",
                        image_url,
                        name,
                        "phillips-catalog-review",
                    ),
                )
            if not item_id:
                raise SystemExit("Insert failed")

        print(f"database: {DB_PATH}")
        print(f"company:  {company['name']} #{company_id}")
        print(f"items:    {len(unique)} catalog rows, {with_images} with a demo picture")
        print(f"period:   {PERIOD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
