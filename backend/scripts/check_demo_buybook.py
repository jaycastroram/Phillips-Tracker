"""Acceptance check for the demo-only Tito's & LALO buy book.

Runs against the app's own TestClient and the database it is configured with
(SQLite locally, Postgres 16 with DATABASE_URL set). It creates nothing and
deletes nothing: the page it checks reads one shipped file.

    python backend/scripts/check_demo_buybook.py
    SMARTBUY_DB_PATH=/tmp/scratch.db python backend/scripts/check_demo_buybook.py

The controls themselves are proved in a browser (Playwright drives the page:
filtering, ticking, the count, the pager and the printed document); this script
proves what the server sends.

What it proves:

1.  the route answers 200 for an anonymous request, as one self-contained
    document with no external script, stylesheet or font
2.  the payload holds every distinct product in the shipped CSV once - 19 items,
    8 Tito's and 11 LALO - in reading order, though the file repeats each of
    them once per note and sort slot (77 rows), each with brand, name, image,
    channel and type, and no product twice
3.  the toolbar the book always had is there: search, brand, channel and
    product type, Reset Search, Select All, Print Buy Book (n)
4.  there is no price, no period control, no server call and no form POST
5.  it is set to noindex in both the headers and the document, and the route is
    absent from the OpenAPI schema, so nothing links to or crawls it
6.  the page is rendered without opening the database at all
7.  a missing CSV is a 404 that renders no item - never the catalog
8.  the existing surfaces still answer: health and a company's public config
    are unchanged, and no company's buy book is served by this path
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import tempfile
from pathlib import Path

_SCRATCH_DB = str(Path(tempfile.gettempdir()) / "smartbuy-demo-buybook-check.db")
_OWNS_SCRATCH = not os.environ.get("DATABASE_URL") and not os.environ.get("SMARTBUY_DB_PATH")
if _OWNS_SCRATCH:
    os.environ["SMARTBUY_DB_PATH"] = _SCRATCH_DB

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

import database  # noqa: E402
from app import app  # noqa: E402
from config import DEMO_BUYBOOK_CSV  # noqa: E402

ROUTE = "/demo/tito-lalo/buybook"
BRAND_ORDER = ["Tito's", "LALO"]
# The page shows one tile per product; the shipped file lists each product once
# per note and sort slot, so its 77 rows collapse to these 19 products.
EXPECTED_TOTAL = 19
EXPECTED_BRANDS = {"Tito's": 8, "LALO": 11}
CSV_TOTAL = 77
CSV_BRANDS = {"Tito's": 33, "LALO": 44}

FAILURES: list[str] = []


def check(label: str, ok: bool, detail: object = "") -> bool:
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        print(f"      {detail!r}")
        FAILURES.append(label)
    return ok


def read_csv() -> list[dict[str, str]]:
    with DEMO_BUYBOOK_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
        return [
            row
            for row in csv.DictReader(handle)
            if (row.get("Brand") or "").strip() and (row.get("Name") or "").strip()
        ]


def payload_of(body: str) -> list[dict[str, str]]:
    match = re.search(
        r'<script id="demo-items" type="application/json">(.*?)</script>', body, re.S
    )
    if match is None:
        return []
    return json.loads(match.group(1))


def main() -> None:
    rows = read_csv()
    csv_items = [
        (row["Brand"].strip(), row["Name"].strip()) for row in rows
    ]
    # First occurrence of each product, which is the copy the page keeps.
    distinct: list[tuple[str, str]] = []
    for pair in csv_items:
        if pair not in distinct:
            distinct.append(pair)
    expected_order = [name for brand in BRAND_ORDER for b, name in distinct if b == brand]

    client = TestClient(app)

    # -- 1. the page itself -------------------------------------------------
    response = client.get(ROUTE)
    body = response.text
    check("anonymous GET is 200", response.status_code == 200, response.status_code)
    check("served as HTML", response.headers.get("content-type", "").startswith("text/html"),
          response.headers.get("content-type"))
    check("nothing is loaded from elsewhere", "<script src" not in body and "<link " not in body)
    check("the only external references are images",
          set(re.findall(r'src="([^"]+)"', body)) <= {url for url in
          [(row.get("Image URL") or "").strip() for row in rows]})

    # -- 2. every shipped row, in reading order ----------------------------
    items = payload_of(body)
    names = [item["name"] for item in items]
    check(f"the payload holds one tile per product - {EXPECTED_TOTAL}",
          len(items) == EXPECTED_TOTAL, len(items))
    check(f"the CSV itself still holds {CSV_TOTAL} rows", len(rows) == CSV_TOTAL, len(rows))
    per_csv = {brand: sum(1 for b, _ in csv_items if b == brand) for brand in CSV_BRANDS}
    check("the CSV's 33 Tito's and 44 LALO rows", per_csv == CSV_BRANDS, per_csv)
    per_brand = {brand: sum(1 for b, _ in distinct if b == brand) for brand in EXPECTED_BRANDS}
    check("which are 8 Tito's and 11 LALO products", per_brand == EXPECTED_BRANDS, per_brand)
    check("no product appears twice", len(names) == len(set(names)),
          [name for name in set(names) if names.count(name) > 1][:5])
    check("every product in the CSV is shown", sorted(names) == sorted(name for _, name in distinct),
          sorted(set(names) ^ {name for _, name in distinct})[:5])
    check("items keep the file's order inside each brand", names == expected_order,
          [(a, b) for a, b in zip(names, expected_order) if a != b][:3])
    check("every item carries its five fields", all(
        item.get("brand") and item.get("name") and item.get("image")
        and item.get("channel") and item.get("productType") and item.get("id")
        for item in items
    ), [item for item in items if not item.get("image")][:2])
    check("brands are grouped Tito's then LALO", [item["brand"] for item in items] ==
          [brand for brand in BRAND_ORDER for _ in range(EXPECTED_BRANDS[brand])],
          [(index, item["brand"]) for index, item in enumerate(items) if
           item["brand"] != [b for b in BRAND_ORDER for _ in range(EXPECTED_BRANDS[b])][index]][:3])
    check("ids are unique", len({item["id"] for item in items}) == len(items))

    # -- 3. the controls the book always had -------------------------------
    check("a search box", 'id="q" type="search"' in body)
    for control in ("brand", "channel", "product-type"):
        check(f"a {control} filter with its options",
              f'<select id="{control}">' in body, control)
    check("every brand is a filter option", all(
        f'<option value="{brand.replace("'", "&#x27;")}">' in body for brand in EXPECTED_BRANDS
    ))
    check("every channel is a filter option", all(
        f'>{value}</option>' in body for value in {(row.get("Channel") or "").strip() for row in rows}
    ))
    check("every product type is a filter option", all(
        f'>{value}</option>' in body for value in {(row.get("Product Type") or "").strip() for row in rows}
    ))
    check("Reset Search", 'id="reset"' in body and "Reset Search" in body)
    check("Select All", 'id="select-all"' in body and "Select All" in body)
    check("Print Buy Book with the count", f'Print Buy Book ({EXPECTED_TOTAL})' in body)
    check("the item count", f'>{EXPECTED_TOTAL} items<' in body)
    check("the pager", 'id="pager"' in body and "Page 1 of 1" in body)
    check("an Include tick on every card is built by the page",
          'box.type = "checkbox"' in body and '"Include"' in body)
    check("the print document is built from the ticked items",
          'id="print-book"' in body and "beforeprint" in body)

    # -- 4. and nothing else ----------------------------------------------
    lowered = body.lower()
    check("no price anywhere", "$" not in body and "price" not in lowered)
    check("no buy-in period control", "period" not in lowered)
    check("no form that posts anywhere", "<form" not in lowered)
    check("no server call from the page", "fetch(" not in body and "xmlhttprequest" not in lowered)

    # -- 5. unreachable, uncrawled -----------------------------------------
    check("X-Robots-Tag says noindex",
          "noindex" in response.headers.get("x-robots-tag", ""), response.headers.get("x-robots-tag"))
    check("the document says noindex, nofollow",
          '<meta name="robots" content="noindex, nofollow">' in body)
    check("the path is not in the OpenAPI schema", ROUTE not in client.get("/openapi.json").text)
    check("the page links to nothing", "<a " not in body)

    # -- 6. no database on this path ---------------------------------------
    original_connect = database.connect

    def refuse_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("the demo buy book opened the database")

    database.connect = refuse_connect  # type: ignore[assignment]
    try:
        offline = client.get(ROUTE)
    finally:
        database.connect = original_connect  # type: ignore[assignment]
    check("it renders with the database unreachable", offline.status_code == 200, offline.status_code)
    check("and it is the same page", offline.text == body)

    # -- 7. a missing file is a 404, not a fallback ------------------------
    missing = str(Path(tempfile.gettempdir()) / "smartbuy-demo-buybook-absent.csv")
    Path(missing).unlink(missing_ok=True)
    os.environ["DEMO_BUYBOOK_CSV"] = missing
    try:
        absent = client.get(ROUTE)
    finally:
        os.environ.pop("DEMO_BUYBOOK_CSV", None)
    check("a missing CSV is a 404", absent.status_code == 404, absent.status_code)
    check("the 404 renders no item", "demo-items" not in absent.text and "Tito" not in absent.text)
    check("the route recovers when the file is back", client.get(ROUTE).status_code == 200)

    # -- 8. the rest of the app is untouched -------------------------------
    check("health still answers", client.get("/api/health").status_code == 200)
    config_response = client.get("/api/public/phillips/config")
    check("a company's public config still answers", config_response.status_code == 200,
          config_response.status_code)
    check("and it is still the public payload",
          "company" in config_response.text.lower() or "name" in config_response.text.lower(),
          config_response.text[:120])
    company_book = client.get("/phillips/buybook")
    check("a company's buy book is not this page",
          "Demo buy book" not in company_book.text and "demo-items" not in company_book.text,
          (company_book.status_code, company_book.text[:80]))
    check("the demo path is not a company slug", client.get("/api/public/demo/config").status_code == 404)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED")
        for failure in FAILURES:
            print(f"  - {failure}")
        raise SystemExit(1)
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
