"""The Tito's & LALO demo buy book: one shipped CSV, one self-contained page.

The demo storefront shipped with a preloaded book of 77 rows - 19 products, each
repeated once per note and sort slot - and that book was overwritten when the
real catalog arrived. The page here brings it back, with the controls the book
always had - search, brand / channel / product type
narrowing, Include ticks, Select All, the item count, the pager and Print Buy
Book (n) - and it is deliberately outside every other code path:

* it reads ``data/demo/tito_and_lalo_buybook.csv`` and nothing else - no
  database, no catalog table, no survey period, no company lookup, so it
  cannot answer with a real storefront's book;
* the filtering, ticking, paging and printing all happen in the page itself,
  so the server sends one document and never queries anything per click;
* when the file is missing it raises, and the route turns that into a 404 -
  there is no fallback to the catalog.

All markup lives in ``render_page`` and the CSV reading in ``load_items``, so
the route itself stays four lines.
"""

from __future__ import annotations

import csv
import html
import json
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
    """Every distinct product in the CSV, in file order.

    The file is read as UTF-8 with a BOM (it is an export from a spreadsheet);
    a row with no brand or no name is not an item and is skipped.

    The shipped export lists the same product once per note and ``Sort`` slot -
    77 rows for 19 products - and the book has no note to tell the copies apart,
    so the later ones read as duplicates on the page. The first copy of each
    brand + name is kept and the repeats are dropped here; the CSV itself is
    shipped untouched.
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
    seen: set[tuple[str, str]] = set()
    for index, row in enumerate(rows):
        brand = (row.get("Brand") or "").strip()
        name = (row.get("Name") or "").strip()
        if not brand or not name:
            continue
        if (brand, name) in seen:
            continue
        seen.add((brand, name))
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


def ordered_items(items: Iterable[DemoItem]) -> list[DemoItem]:
    """Every item in reading order: Tito's block, then LALO's, file order inside."""
    return [item for _, members in group_by_brand(items) for item in members]


def _escape(value: str) -> str:
    return html.escape(value, quote=True)


def payload(items: Sequence[DemoItem]) -> str:
    """The items as JSON for the page's own script.

    ``<`` is escaped so a name can never close the script block it sits in;
    that form is still valid JSON for the browser.
    """
    rows = [
        {
            "id": f"{index:03d}",
            "brand": item.brand,
            "name": item.name,
            "channel": item.channel,
            "productType": item.product_type,
            "image": item.image_url,
        }
        for index, item in enumerate(ordered_items(items), start=1)
    ]
    return json.dumps(rows, ensure_ascii=False).replace("<", "\\u003c")


PAGE_CSS = """
:root { color-scheme: light; --ink: #111; --muted: #5c5c5c; --line: #d6d6d6; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; }
body {
  color: var(--ink);
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto,
    "Helvetica Neue", Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 1180px; margin: 0 auto; padding: 26px 26px 44px; }
[hidden] { display: none !important; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }

.masthead { border-bottom: 2px solid var(--ink); padding-bottom: 9px; }
.masthead h1 { font-size: 25px; line-height: 1.15; margin: 0 0 4px; letter-spacing: 0.01em; }
.masthead p { margin: 0; font-size: 10.5px; letter-spacing: 0.14em; text-transform: uppercase; color: var(--muted); }

.toolbar {
  display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px 14px;
  padding: 16px 0 14px; border-bottom: 1px solid var(--line);
}
.toolbar label { display: flex; flex-direction: column; gap: 4px; font-size: 10.5px;
  letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted); }
.toolbar input, .toolbar select {
  font: inherit; font-size: 13.5px; color: var(--ink); background: #fff;
  border: 1px solid #bfbfbf; border-radius: 3px; padding: 7px 9px; min-width: 132px;
}
.toolbar input[type="search"] { min-width: 200px; }
.toolbar input:focus, .toolbar select:focus, .toolbar button:focus-visible {
  outline: 2px solid #111; outline-offset: 1px;
}
.toolbar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-left: auto; }
button {
  font: inherit; font-size: 13px; border-radius: 3px; cursor: pointer; white-space: nowrap;
  padding: 8px 12px; border: 1px solid #111; background: #fff; color: var(--ink);
}
button.primary { background: #111; color: #fff; border-color: #111; }
button:disabled { opacity: 0.4; cursor: default; }
.count { font-size: 12.5px; color: var(--muted); white-space: nowrap; }

.pager { display: flex; align-items: center; justify-content: center; gap: 10px;
  padding: 12px 0 0; font-size: 12.5px; color: var(--muted); }

.book { padding-top: 18px; }
.brand + .brand { margin-top: 34px; }
.brand h2 { font-size: 19px; margin: 0 0 14px; padding-bottom: 6px;
  border-bottom: 1px solid var(--line); letter-spacing: 0.01em; }
.grid { list-style: none; margin: 0; padding: 0; display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 20px 16px; }

.card { position: relative; break-inside: avoid; page-break-inside: avoid; }
.card .pick { position: absolute; top: 7px; left: 7px; z-index: 1; display: flex;
  align-items: center; gap: 5px; padding: 3px 7px 3px 5px; border-radius: 3px;
  background: rgba(255, 255, 255, 0.92); border: 1px solid #d9d9d9;
  font-size: 10.5px; letter-spacing: 0.06em; text-transform: uppercase; color: #333;
  cursor: pointer; }
.card .pick input { accent-color: #111; margin: 0; width: 13px; height: 13px; }
.card .thumb { width: 100%; aspect-ratio: 1 / 1; background: #f4f4f4;
  display: flex; align-items: center; justify-content: center; overflow: hidden; }
.card .thumb img { width: 100%; height: 100%; object-fit: contain; display: block; }
.card .name { font-size: 13px; line-height: 1.3; margin: 8px 0 2px; font-weight: 600; }
.card .meta { font-size: 11.5px; line-height: 1.35; margin: 0; color: var(--muted); }
.card.is-off .thumb, .card.is-off .name, .card.is-off .meta { opacity: 0.35; }

.empty { padding: 40px 0; color: var(--muted); font-size: 14px; }

/* The print document is built from the ticked items only, so what prints is
   what the button counts - never the screen state, filters included. */
#print-book { display: none; }
.print-masthead { border-bottom: 2px solid #111; padding-bottom: 8px; margin-bottom: 18px; }
.print-masthead h1 { font-size: 17pt; margin: 0 0 3px; }
.print-masthead p { margin: 0; font-size: 7pt; letter-spacing: 0.14em;
  text-transform: uppercase; color: #555; }
#print-book .brand + .brand { break-before: page; page-break-before: always; margin-top: 0; }
#print-book .brand h2 { font-size: 13pt; margin: 0 0 9px; padding-bottom: 5px;
  break-after: avoid; page-break-after: avoid; }
#print-book .grid { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 9px 8px; }
#print-book .thumb { background: #fff; border: 1px solid #e4e4e4; }
#print-book .name { font-size: 8.5pt; margin: 4px 0 1px; line-height: 1.22; }
#print-book .meta { font-size: 7.2pt; line-height: 1.25; }

@page { size: letter portrait; margin: 14mm 12mm 12mm; }

@media (max-width: 900px) {
  .wrap { padding: 20px 16px 32px; }
  .grid { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px 12px; }
  .toolbar-actions { margin-left: 0; }
}
@media (max-width: 640px) {
  .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .toolbar input[type="search"] { min-width: 0; width: 100%; }
  .toolbar label { flex: 1 1 140px; }
}

@media print {
  body { background: #fff; }
  .wrap { max-width: none; margin: 0; padding: 0; }
  .wrap > * { display: none !important; }
  #print-book { display: block; }
  #print-book .brand, #print-book .card, #print-book .thumb {
    -webkit-print-color-adjust: exact; print-color-adjust: exact;
  }
}
"""

PAGE_JS = """
(function () {
  "use strict";
  var items = JSON.parse(document.getElementById("demo-items").textContent);
  var brandOrder = JSON.parse(document.getElementById("demo-brands").textContent);
  var state = { query: "", brand: "", channel: "", productType: "", page: 0 };
  var selected = new Set(items.map(function (item) { return item.id; }));

  var book = document.getElementById("book");
  var countEl = document.getElementById("count");
  var printButton = document.getElementById("print");
  var selectAllButton = document.getElementById("select-all");
  var pager = document.getElementById("pager");
  var pageLabel = document.getElementById("page-label");
  var prevButton = document.getElementById("prev");
  var nextButton = document.getElementById("next");
  var searchInput = document.getElementById("q");

  function matches(item) {
    if (state.brand && item.brand !== state.brand) return false;
    if (state.channel && item.channel !== state.channel) return false;
    if (state.productType && item.productType !== state.productType) return false;
    if (!state.query) return true;
    var haystack = [item.name, item.brand, item.channel, item.productType]
      .join(" ").toLowerCase();
    return haystack.indexOf(state.query) !== -1;
  }

  function filtered() {
    return items.filter(matches);
  }

  function pages() {
    var out = [];
    var visible = filtered();
    brandOrder.forEach(function (brand) {
      var members = visible.filter(function (item) { return item.brand === brand; });
      if (members.length) out.push({ brand: brand, items: members });
    });
    visible.forEach(function (item) {
      if (brandOrder.indexOf(item.brand) === -1) {
        var existing = out.filter(function (page) { return page.brand === item.brand; })[0];
        if (existing) existing.items.push(item);
        else out.push({ brand: item.brand, items: [item] });
      }
    });
    return out;
  }

  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function cardEl(item) {
    var card = element("li", "card");
    var pick = element("label", "pick");
    var box = document.createElement("input");
    box.type = "checkbox";
    box.checked = selected.has(item.id);
    box.setAttribute("aria-label", "Include " + item.name);
    box.addEventListener("change", function () {
      if (box.checked) selected.add(item.id); else selected.delete(item.id);
      card.classList.toggle("is-off", !box.checked);
      syncCounts();
    });
    pick.appendChild(box);
    pick.appendChild(element("span", "", "Include"));
    card.appendChild(pick);

    var thumb = element("div", "thumb");
    if (item.image) {
      var img = document.createElement("img");
      img.src = item.image;
      img.alt = item.name;
      img.referrerPolicy = "no-referrer";
      thumb.appendChild(img);
    }
    card.appendChild(thumb);
    card.appendChild(element("h3", "name", item.name));

    var meta = element("p", "meta");
    if (item.channel) meta.appendChild(element("span", "channel", item.channel));
    if (item.channel && item.productType) meta.appendChild(document.createTextNode(" \\u00b7 "));
    if (item.productType) meta.appendChild(element("span", "product-type", item.productType));
    if (meta.childNodes.length) card.appendChild(meta);
    return card;
  }

  function render() {
    var all = pages();
    if (state.page > all.length - 1) state.page = Math.max(all.length - 1, 0);
    book.textContent = "";
    if (!all.length) {
      book.appendChild(element("p", "empty", "No items match these filters."));
    } else {
      var page = all[state.page];
      var section = element("section", "brand");
      section.dataset.brand = page.brand;
      section.appendChild(element("h2", "", page.brand));
      var grid = element("ul", "grid");
      page.items.forEach(function (item) { grid.appendChild(cardEl(item)); });
      section.appendChild(grid);
      book.appendChild(section);
    }
    pager.hidden = all.length <= 1;
    pageLabel.textContent = "Page " + (all.length ? state.page + 1 : 0) + " of " + all.length;
    prevButton.disabled = state.page <= 0;
    nextButton.disabled = state.page >= all.length - 1;
    syncCounts();
  }

  function syncCounts() {
    var visible = filtered().length;
    var picked = selected.size;
    countEl.textContent = visible.toLocaleString() + (visible === 1 ? " item" : " items");
    printButton.textContent = "Print Buy Book (" + picked + ")";
    printButton.disabled = picked === 0;
    var visibleItems = filtered();
    var allOn = visibleItems.length > 0 && visibleItems.every(function (item) {
      return selected.has(item.id);
    });
    selectAllButton.textContent = allOn ? "Clear Selection" : "Select All";
    selectAllButton.disabled = visibleItems.length === 0;
    document.querySelectorAll(".card").forEach(function (card) {
      var box = card.querySelector("input");
      card.classList.toggle("is-off", box && !box.checked);
    });
  }

  function buildPrintBook() {
    var root = document.getElementById("print-book");
    root.textContent = "";
    var picked = items.filter(function (item) { return selected.has(item.id); });
    var head = element("header", "print-masthead");
    head.appendChild(element("h1", "", "Tito's & LALO"));
    head.appendChild(element("p", "", "Demo buy book \\u00b7 " + picked.length +
      (picked.length === 1 ? " item" : " items")));
    root.appendChild(head);
    brandOrder.forEach(function (brand) {
      var members = picked.filter(function (item) { return item.brand === brand; });
      if (!members.length) return;
      var section = element("section", "brand");
      section.dataset.brand = brand;
      section.appendChild(element("h2", "", brand));
      var grid = element("ul", "grid");
      members.forEach(function (item) {
        var card = element("li", "card");
        var thumb = element("div", "thumb");
        if (item.image) {
          var img = document.createElement("img");
          img.src = item.image;
          img.alt = item.name;
          img.referrerPolicy = "no-referrer";
          thumb.appendChild(img);
        }
        card.appendChild(thumb);
        card.appendChild(element("h3", "name", item.name));
        var meta = element("p", "meta");
        if (item.channel) meta.appendChild(element("span", "channel", item.channel));
        if (item.channel && item.productType) meta.appendChild(document.createTextNode(" \\u00b7 "));
        if (item.productType) meta.appendChild(element("span", "product-type", item.productType));
        if (meta.childNodes.length) card.appendChild(meta);
        grid.appendChild(card);
      });
      section.appendChild(grid);
      root.appendChild(section);
    });
  }

  searchInput.addEventListener("input", function () {
    state.query = searchInput.value.trim().toLowerCase();
    state.page = 0;
    render();
  });
  ["brand", "channel", "product-type"].forEach(function (id) {
    var select = document.getElementById(id);
    select.addEventListener("change", function () {
      state[id === "product-type" ? "productType" : id] = select.value;
      state.page = 0;
      render();
    });
  });
  document.getElementById("reset").addEventListener("click", function () {
    state.query = ""; state.brand = ""; state.channel = ""; state.productType = ""; state.page = 0;
    searchInput.value = "";
    ["brand", "channel", "product-type"].forEach(function (id) {
      document.getElementById(id).value = "";
    });
    render();
  });
  selectAllButton.addEventListener("click", function () {
    var visible = filtered();
    var allOn = visible.length > 0 && visible.every(function (item) { return selected.has(item.id); });
    visible.forEach(function (item) {
      if (allOn) selected.delete(item.id); else selected.add(item.id);
    });
    render();
  });
  prevButton.addEventListener("click", function () { state.page = Math.max(state.page - 1, 0); render(); });
  nextButton.addEventListener("click", function () {
    var all = pages();
    state.page = Math.min(state.page + 1, Math.max(all.length - 1, 0));
    render();
  });
  printButton.addEventListener("click", function () {
    buildPrintBook();
    window.print();
  });
  window.addEventListener("beforeprint", buildPrintBook);

  render();
})();
"""


def _select_options(values: Iterable[str]) -> str:
    return "\n".join(
        f'<option value="{_escape(value)}">{_escape(value)}</option>' for value in values
    )


def _distinct(items: Sequence[DemoItem], field: str) -> list[str]:
    seen: list[str] = []
    for item in ordered_items(items):
        value = getattr(item, field)
        if value and value not in seen:
            seen.append(value)
    return seen


def render_page(items: Sequence[DemoItem]) -> str:
    """One self-contained HTML document: the book, its controls and its print.

    The only external references are the item images themselves; there is no
    script tag with a source, no stylesheet link and no font request, so the
    page works from the bytes it was served and never waits on the app's own
    assets.
    """
    total = len(items)
    brand_options = _distinct(items, "brand")
    channel_options = _distinct(items, "channel")
    type_options = _distinct(items, "product_type")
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

<section class="toolbar" aria-label="Buy book controls">
<label>Search
<input id="q" type="search" placeholder="Item, brand, channel, type..." autocomplete="off">
</label>
<label>Brand
<select id="brand"><option value="">All brands</option>
{_select_options(brand_options)}
</select>
</label>
<label>Channel
<select id="channel"><option value="">All channels</option>
{_select_options(channel_options)}
</select>
</label>
<label>Product Type
<select id="product-type"><option value="">All product types</option>
{_select_options(type_options)}
</select>
</label>
<div class="toolbar-actions">
<button id="reset" type="button">Reset Search</button>
<button id="select-all" type="button">Select All</button>
<button id="print" class="primary" type="button">Print Buy Book ({total})</button>
<span id="count" class="count">{total} items</span>
</div>
</section>

<div class="pager" id="pager" hidden>
<button id="prev" type="button">Back</button>
<span id="page-label">Page 1 of 1</span>
<button id="next" type="button">Next</button>
</div>

<main class="book" id="book" aria-label="Buy book items"></main>
<noscript><p class="empty">This page needs JavaScript to filter and print the book.</p></noscript>
</div>

<div id="print-book"></div>

<script id="demo-brands" type="application/json">{json.dumps(list(BRAND_ORDER))}</script>
<script id="demo-items" type="application/json">{payload(items)}</script>
<script>{PAGE_JS}</script>
</body>
</html>
"""
