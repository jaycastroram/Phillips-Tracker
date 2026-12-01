from __future__ import annotations

import os

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from config import CORS_ORIGINS, FRONTEND_DIST
from database import company_by_public_book_token, connect, get_sheet_config, resolve_optional_company_scope
from init_db import init_db
from routes.auth import get_current_user
from routes import auth, demo_buybook, items, admin, buy_book_pdf, public, uploads, zoho_analytics

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

init_db()

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="MRL SmartBuy Tracker API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(auth.router)
app.include_router(items.router)
app.include_router(admin.router)
app.include_router(buy_book_pdf.router)
app.include_router(public.router)
app.include_router(uploads.router)
app.include_router(zoho_analytics.router)
# The demo book sits outside the company lookup on purpose, and it is included
# before the frontend catch-all so its path is never answered by the SPA.
app.include_router(demo_buybook.router)


# ---------------------------------------------------------------------------
# Shared endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/sheets")
def get_sheets(company_id: int | None = None, user=Depends(get_current_user)) -> dict:
    scoped = resolve_optional_company_scope(user, company_id)
    if scoped is None:
        return {"sheets": get_sheet_config(all_companies=True)}
    return {"sheets": get_sheet_config(scoped)}


# ---------------------------------------------------------------------------
# Retired public Buy Book link
# ---------------------------------------------------------------------------

@app.get("/book/{token}", include_in_schema=False)
def redirect_retired_book_link(token: str):
    """A /book/<token> link now opens the storefront's own book page.

    The token page is gone; storefronts that still embed the old link land on
    the same period's book instead of a 404, and an unknown token stays a
    plain 404.
    """
    with connect() as conn:
        company = company_by_public_book_token(conn, token)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Book not found")
    return RedirectResponse(url=f"/{company['slug']}/buybook", status_code=302)


# ---------------------------------------------------------------------------
# Frontend static files (production)
# ---------------------------------------------------------------------------

if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend(full_path: str) -> FileResponse:
        requested_file = FRONTEND_DIST / full_path
        if full_path and requested_file.is_file():
            return FileResponse(requested_file)
        return FileResponse(FRONTEND_DIST / "index.html")


# ---------------------------------------------------------------------------
# Dev entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
