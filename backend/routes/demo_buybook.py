"""The demo-only Tito's & LALO buy book page.

One route, no database, no auth, no links to it from anywhere: it exists so a
customer can be handed the URL of the book the demo storefront shipped with.
Every byte of it comes from the shipped CSV through ``demo_buybook``; a missing
file is a 404, never an empty book and never the real catalog.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import HTMLResponse

from demo_buybook import DemoBuyBookUnavailable, load_items, render_page

router = APIRouter(tags=["demo"])

DEMO_PATH = "/demo/tito-lalo/buybook"


@router.get(DEMO_PATH, include_in_schema=False)
def demo_buy_book() -> HTMLResponse:
    try:
        items = load_items()
    except DemoBuyBookUnavailable as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo buy book not found") from exc
    return HTMLResponse(
        render_page(items),
        headers={
            # The meta tags say the same thing to a crawler that reads the page;
            # this catches the ones that stop at the response headers.
            "X-Robots-Tag": "noindex, nofollow",
            "Cache-Control": "public, max-age=300",
        },
    )
