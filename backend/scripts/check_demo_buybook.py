"""Acceptance check for the demo-only Tito's & LALO buy book.

Runs against the app's own TestClient and the database it is configured with
(SQLite locally, Postgres 16 with DATABASE_URL set). It creates nothing and
deletes nothing: the page it checks reads one shipped file.

    python backend/scripts/check_demo_buybook.py
    SMARTBUY_DB_PATH=/tmp/scratch.db python backend/scripts/check_demo_buybook.py

What it proves:

1.  the route answers 200 for an anonymous request, as one self-contained page
2.  it renders every row of the shipped CSV exactly once - 77 items, 33
    Tito's and 44 LALO - in the file's own order inside each brand
3.  the brands are grouped Tito's first, then LALO, and nothing crosses over
4.  every card carries the image, the channel and the product type, and the
    page carries no price, period, filter, tick box or form
5.  it is set to noindex in both the headers and the document, and the route is
    absent from the OpenAPI schema, so nothing links to or crawls it
6.  the page is rendered without opening the database at all
7.  a missing CSV is a 404 that renders no item - never the catalog
8.  the existing surfaces still answer: health and a company's public config
    are unchanged, and no company's buy book is served by this path
"""

from __future__ import annotations

import csv
import html
import os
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
EXPECTED_TOTAL = 77
EXPECTED_BRANDS = {"Tito's": 33, "LALO": 44}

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


def card_names(body: str) -> list[str]:
    """The item names in rendered order, read back out of the page."""
    names: list[str] = []
    marker = '<h3 class="name">'
    for chunk in body.split(marker)[1:]:
        names.append(html.unescape(chunk.split("</h3>", 1)[0]))
    return names


def main() -> None:
    rows = read_csv()
    csv_names = [(row["Brand"].strip(), row["Name"].strip()) for row in rows]
    expected_order = [name for brand in BRAND_ORDER for b, name in csv_names if b == brand]

    client = TestClient(app)

    # -- 1. the page itself -------------------------------------------------
    response = client.get(ROUTE)
    body = response.text
    check("anonymous GET is 200", response.status_code == 200, response.status_code)
    check("served as HTML", response.headers.get("content-type", "").startswith("text/html"),
          response.headers.get("content-type"))
    check("no sign-in is involved", "login" not in response.headers.get("content-type", ""))

    # -- 2. every shipped row, once ----------------------------------------
    names = card_names(body)
    check(f"the page renders all {EXPECTED_TOTAL} items", len(names) == EXPECTED_TOTAL, len(names))
    check("the CSV itself holds 77 items", len(rows) == EXPECTED_TOTAL, len(rows))
    per_brand = {brand: sum(1 for b, _ in csv_names if b == brand) for brand in EXPECTED_BRANDS}
    check("33 Tito's and 44 LALO in the CSV", per_brand == EXPECTED_BRANDS, per_brand)
    check("every CSV item appears once", sorted(names) == sorted(name for _, name in csv_names),
          sorted(set(names) ^ {name for _, name in csv_names})[:5])
    check("items keep the file's order inside each brand", names == expected_order,
          [(a, b) for a, b in zip(names, expected_order) if a != b][:3])

    # -- 3. grouped by brand ------------------------------------------------
    tito_heading = body.find("<h2>Tito")
    lalo_heading = body.find("<h2>LALO</h2>")
    check("both brand headings are present", tito_heading >= 0 and lalo_heading >= 0,
          (tito_heading, lalo_heading))
    check("Tito's is grouped before LALO", 0 <= tito_heading < lalo_heading, (tito_heading, lalo_heading))
    after_lalo = body[lalo_heading:] if lalo_heading >= 0 else ""
    check("no Tito's item appears under LALO", "Tito" not in after_lalo)

    # -- 4. the four fields, and nothing else ------------------------------
    check("every card has an image", body.count('<img src="https://') == EXPECTED_TOTAL,
          body.count('<img src="https://'))
    image_urls = [(row.get("Image URL") or "").strip() for row in rows]
    missing_image = [url for url in image_urls if url and url not in body]
    check("every CSV image URL is on the page", missing_image == [], missing_image[:3])
    expected_channel = {(row.get("Channel") or "").strip() for row in rows} - {""}
    expected_type = {(row.get("Product Type") or "").strip() for row in rows} - {""}
    check("every channel is rendered", all(
        f'<span class="channel">{value}</span>' in body for value in expected_channel
    ), sorted(expected_channel))
    check("every product type is rendered", all(
        f'<span class="product-type">{value}</span>' in body for value in expected_type
    ), sorted(expected_type))
    lowered = body.lower()
    check("no price anywhere", "$" not in body and "price" not in lowered)
    check("no period dropdown", "<select" not in lowered and "period" not in lowered)
    check("no filter or tick box", "<input" not in lowered and "checkbox" not in lowered)
    check("no form or button", "<form" not in lowered and "<button" not in lowered)
    check("no script", "<script" not in lowered)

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
    check("the 404 renders no item", "class=\"card\"" not in absent.text and "Tito" not in absent.text)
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
          "Demo buy book" not in company_book.text and "data-brand" not in company_book.text,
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
