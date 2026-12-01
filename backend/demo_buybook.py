"""The Tito's & LALO demo buy book: one shipped CSV, one printable page.

The demo storefront shipped with a preloaded book of 77 items and that book was
overwritten when the real catalog arrived. The page here brings it back for
demonstration only, and it is deliberately outside every other code path:

* it reads ``data/demo/tito_and_lalo_buybook.csv`` and nothing else - no
  database, no catalog table, no survey period, no company lookup, so it
  cannot answer with a real storefront's book;
* it renders every row of that file as-is: brand, name, image, channel and
  product type, grouped by brand, with no period, filters, ticks or price;
* when the file is missing it raises, and the route turns that into a 404 -
  there is no fallback to the catalog.

All geometry lives in ``render_page`` and the CSV reading in ``load_items``,
so the route itself stays four lines.
"""

from __future__ import annotations

import csv
import html
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from config import DEMO_BUYBOOK_CSV

# The two brands the demo book is for, in the order the page groups them. A
# brand the file grows later still renders, after these, in file order.
BRAND_ORDER = ("Tito's", "LALO")


class DemoBuyBookUnavailable(Exception):
    """The shipped CSV is missing or holds no readable item."""


@dataclass(frozen=True)
class DemoItem:
    sort: int
    brand: str
    name: str
    channel: str
    product_type: str
    image_url: str


def csv_path() -> Path:
    """The shipped CSV, unless DEMO_BUYBOOK_CSV points somewhere else.

    The override exists so a check can render from its own file, or from a path
    that does not exist to prove the route 404s.
    """
    override = os.environ.get("DEMO_BUYBOOK_CSV", "").strip()
    return Path(override) if override else DEMO_BUYBOOK_CSV


def _sort_key(row: dict[str, str], fallback: int) -> int:
    raw = (row.get("Sort") or "").strip()
    try:
        return int(raw)
    except ValueError:
        return fallback


def load_items(path: Path | None = None) -> list[DemoItem]:
    """Every item in the CSV, in file order.

    The file is read as UTF-8 with a BOM (it is an export from a spreadsheet);
    a row with no brand or no name is not an item and is skipped.
    """
    source = path or csv_path()
    try:
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except FileNotFoundError as exc:
        raise DemoBuyBookUnavailable(f"no demo buy book at {source}") from exc
    except OSError as exc:
        raise DemoBuyBookUnavailable(f"cannot read the demo buy book at {source}") from exc

    items: list[DemoItem] = []
    for index, row in enumerate(rows):
        brand = (row.get("Brand") or "").strip()
        name = (row.get("Name") or "").strip()
        if not brand or not name:
            continue
        items.append(
            DemoItem(
                sort=_sort_key(row, index),
                brand=brand,
                name=name,
                channel=(row.get("Channel") or "").strip(),
                product_type=(row.get("Product Type") or "").strip(),
                image_url=(row.get("Image URL") or "").strip(),
            )
        )

    if not items:
        raise DemoBuyBookUnavailable(f"the demo buy book at {source} holds no items")
    return items


def group_by_brand(items: Iterable[DemoItem]) -> list[tuple[str, list[DemoItem]]]:
    """Items grouped per brand, Tito's first, then LALO, then anything else.

    Inside a brand the file's ``Sort`` decides the order; the file's own order
    breaks a tie, so a duplicated sort can never shuffle between requests.
    """
    ordered = list(enumerate(items))
    brands: list[str] = [brand for brand in BRAND_ORDER]
    for _, item in ordered:
        if item.brand not in brands:
            brands.append(item.brand)

    groups: list[tuple[str, list[DemoItem]]] = []
    for brand in brands:
        members = [(index, item) for index, item in ordered if item.brand == brand]
        if not members:
            continue
        members.sort(key=lambda pair: (pair[1].sort, pair[0]))
        groups.append((brand, [item for _, item in members]))
    return groups


def _escape(value: str) -> str:
    return html.escape(value, quote=True)


def _card(item: DemoItem) -> str:
    image = ""
    if item.image_url:
        image = (
            f'<img src="{_escape(item.image_url)}" alt="{_escape(item.name)}" '
            'referrerpolicy="no-referrer">'
        )
    meta: list[str] = []
    if item.channel:
        meta.append(f'<span class="channel">{_escape(item.channel)}</span>')
    if item.product_type:
        meta.append(f'<span class="product-type">{_escape(item.product_type)}</span>')
    meta_html = ""
    if meta:
        meta_html = f'<p class="meta">{" · ".join(meta)}</p>'
    return (
        '<li class="card">'
        f'<div class="thumb">{image}</div>'
        f'<h3 class="name">{_escape(item.name)}</h3>'
        f"{meta_html}"
        "</li>"
    )


def _brand_section(brand: str, items: Sequence[DemoItem]) -> str:
    cards = "\n".join(_card(item) for item in items)
    return (
        f'<section class="brand" data-brand="{_escape(brand)}">'
        f"<h2>{_escape(brand)}</h2>"
        f'<ul class="grid">{cards}</ul>'
        "</section>"
    )


PAGE_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; }
body {
  color: #111;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto,
    "Helvetica Neue", Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 1080px; margin: 0 auto; padding: 30px 26px 46px; }
.masthead { border-bottom: 2px solid #111; padding-bottom: 10px; margin-bottom: 24px; }
.masthead h1 { font-size: 26px; line-height: 1.15; margin: 0 0 5px; letter-spacing: 0.01em; }
.masthead p { margin: 0; font-size: 11px; letter-spacing: 0.14em; text-transform: uppercase; color: #5c5c5c; }
.brand + .brand { margin-top: 38px; }
.brand h2 {
  font-size: 20px; margin: 0 0 16px; padding-bottom: 7px;
  border-bottom: 1px solid #d6d6d6; letter-spacing: 0.01em;
}
.grid {
  list-style: none; margin: 0; padding: 0;
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 22px 18px;
}
.card { break-inside: avoid; page-break-inside: avoid; }
.thumb {
  width: 100%; aspect-ratio: 1 / 1; background: #f4f4f4;
  display: flex; align-items: center; justify-content: center; overflow: hidden;
}
.thumb img { width: 100%; height: 100%; object-fit: contain; display: block; }
.card .name { font-size: 13px; line-height: 1.3; margin: 9px 0 3px; font-weight: 600; }
.card .meta { font-size: 11.5px; line-height: 1.35; margin: 0; color: #555; }

@media (max-width: 720px) {
  .wrap { padding: 20px 16px 32px; }
  .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px 12px; }
}

@page { size: letter portrait; margin: 14mm 12mm 12mm; }

@media print {
  .wrap { max-width: none; margin: 0; padding: 0; }
  .masthead { margin-bottom: 12px; padding-bottom: 6px; }
  .masthead h1 { font-size: 17pt; }
  .masthead p { font-size: 7pt; }
  .brand + .brand { break-before: page; page-break-before: always; margin-top: 0; }
  .brand h2 {
    font-size: 13pt; margin: 0 0 9px; padding-bottom: 5px;
    break-after: avoid; page-break-after: avoid;
  }
  .grid { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 9px 8px; }
  .thumb { background: #fff; border: 1px solid #e4e4e4; }
  .card .name { font-size: 8.5pt; margin: 4px 0 1px; line-height: 1.22; }
  .card .meta { font-size: 7.2pt; line-height: 1.25; }
  .brand, .card, .thumb { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
"""


def render_page(items: Sequence[DemoItem]) -> str:
    """One self-contained HTML document for the whole book.

    The only external references are the item images themselves; there is no
    script, no stylesheet link and no font request, so the page prints from the
    bytes it was served and never waits on the app's own assets.
    """
    groups = group_by_brand(items)
    sections = "\n".join(_brand_section(brand, members) for brand, members in groups)
    total = sum(len(members) for _, members in groups)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="googlebot" content="noindex, nofollow">
<title>Tito's &amp; LALO — Demo Buy Book</title>
<style>{PAGE_CSS}</style>
</head>
<body>
<div class="wrap">
<header class="masthead">
<h1>Tito's &amp; LALO</h1>
<p>Demo buy book &middot; {total} items</p>
</header>
{sections}
</div>
</body>
</html>
"""
