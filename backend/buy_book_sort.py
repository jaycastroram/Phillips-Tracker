"""The Buy Book's item order: one rule, shared by the page and the PDF.

The book used to order items by the catalog record's ``sort_order``, one
account-wide number per item. That number interleaves brands, so inside a
brand block the printed sequence doubled back on itself. The owner's ruling is
that a buy-in line's own **Multi-Order Sort** wins, and every item without one
falls back to its printed name.

The name comparison is natural and size-aware: "T-Shirt S, M, L, XL, 2XL, 3XL,
4XL" is the sequence a person reads, not the alphabetical one. Case, spacing
and punctuation are folded away before comparing, and a blank name sorts last.
Ties break on the NetSuite item number, then on the row id, so the order is
total and stable for a given data set.

``sort_order`` and ``buy_book_sort_order`` are deliberately never read here:
the item screens order by them and the nightly NetSuite sync rewrites them, so
they cannot be the book's sequence.

This module is mirrored by ``frontend/src/buyBookGrouping.ts`` (the page sorts
in the browser); ``check_buy_book_sort.py`` pins both to the same expectations.
"""

from __future__ import annotations

import re
from typing import Any

# The ladder a person reads. ``xs`` and the extended sizes are included so a
# name that states one still lands in the right place; a name with no size
# token sorts before the sized ones.
SIZE_RANK: dict[str, int] = {
    "xs": 0,
    "s": 1,
    "m": 2,
    "l": 3,
    "xl": 4,
    "2xl": 5,
    "3xl": 6,
    "4xl": 7,
    "5xl": 8,
    "6xl": 9,
}

_FOLD = re.compile(r"[^a-z0-9]+")
_NATURAL = re.compile(r"\d+|\D+")


def fold_name(value: Any) -> str:
    """Case, spacing and punctuation folded away, the way the name is compared."""
    return " ".join(_FOLD.sub(" ", str(value or "").lower()).split())


def natural_key(text: str) -> tuple[tuple[int, Any], ...]:
    """A natural-comparison key: digit runs compare as numbers, everything else as text.

    ``("uv", "50", "ml")`` sorts before ``("uv", "100", "ml")``; a digit run
    sorts before a word at the same position, so "Titos 02" precedes
    "Titos Jalapeno" — the same rule the browser's comparator applies.
    """
    parts: list[tuple[int, Any]] = []
    for chunk in _NATURAL.findall(text):
        if chunk.isdigit():
            parts.append((0, int(chunk)))
        else:
            parts.append((1, chunk))
    return tuple(parts)


def split_size(folded: str) -> tuple[str, int]:
    """A folded name without its trailing size token, and that token's rank."""
    tokens = folded.split()
    if tokens and tokens[-1] in SIZE_RANK:
        return " ".join(tokens[:-1]), SIZE_RANK[tokens[-1]]
    return folded, 0


def multi_order_number(value: Any) -> int:
    """The buy-in line's Multi-Order Sort as a positive int; blank/unreadable is 0."""
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        number = int(float(text))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def printed_name(item: Any) -> str:
    """The title the book prints: the item name, else the NetSuite item number."""
    get = item.get if hasattr(item, "get") else (lambda key, default=None: item[key])
    name = str(get("item_name", "") or "").strip()
    if name:
        return name
    return str(get("netsuite_item_number", "") or "").strip()


def row_id_of(item: Any) -> int:
    get = item.get if hasattr(item, "get") else (lambda key, default=None: item[key])
    try:
        return int(get("id", 0) or 0)
    except (TypeError, ValueError):
        return 0


def book_sort_key(item: Any) -> tuple:
    """The total order inside a group: numbered items first, then names.

    Position by position:

    1. a buy-in line's Multi-Order Sort (ascending), then everything without one
    2. a blank printed name last
    3. the natural, size-aware name
    4. the NetSuite item number, natural
    5. the row id, so two identical rows still have one order
    """
    get = item.get if hasattr(item, "get") else (lambda key, default=None: item[key])
    order = multi_order_number(get("multi_order_sort", 0))
    name = fold_name(printed_name(item))
    number = fold_name(str(get("netsuite_item_number", "") or ""))
    base, size = split_size(name)
    return (
        0 if order else 1,
        order,
        1 if not name else 0,
        natural_key(base),
        size,
        natural_key(number),
        row_id_of(item),
    )


def sort_book_items(items: list[Any]) -> list[Any]:
    """A new list in the book's order; the caller keeps its own."""
    return sorted(items, key=book_sort_key)
