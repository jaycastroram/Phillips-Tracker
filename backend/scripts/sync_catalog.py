"""Reconcile storefront catalogs against the NetSuite item master.

    python backend/scripts/sync_catalog.py --all                 # every storefront, dry run
    python backend/scripts/sync_catalog.py --all --apply         # every storefront, writes
    python backend/scripts/sync_catalog.py --company phillips --apply --report /tmp/run.json
    python backend/scripts/sync_catalog.py --status              # when each store last synced

Dry run unless ``--apply``. Each company is reconciled in its own transaction,
so a failure in one store leaves that store's catalog untouched and never costs
the other stores theirs.

``--all`` covers every active company with a slug: the storefronts the public
route serves. The item master is read once — it is one NetSuite account — and
that one scan feeds every store. One company per run still works with
``--company`` (a slug), else ``NETSUITE_SYNC_COMPANY_SLUG``, else the app's
default company; a nightly run without either flag behaves exactly as before.

Partial failure is visible three ways: each store's outcome is in the report,
the run exits non-zero when any store failed, and ``--status`` (or
``--json --status``) reads the database to show when each store last synced and
whether its last attempt failed.

Read-only towards NetSuite: SuiteQL queries only, no record is ever written.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from catalog_sync import (  # noqa: E402
    sync_all_catalogs,
    sync_catalog,
    sync_status,
)
from config import DEFAULT_COMPANY_SLUG, NETSUITE_SYNC_COMPANY_SLUG  # noqa: E402
from database import connect, fetch_company_by_slug  # noqa: E402
from init_db import init_db  # noqa: E402
from netsuite import SourceError  # noqa: E402


def resolve_company(conn, slug: str):
    """The company this run owns: explicit slug, the scheduler's, or the default."""
    wanted = (slug or NETSUITE_SYNC_COMPANY_SLUG or DEFAULT_COMPANY_SLUG).strip()
    company = fetch_company_by_slug(conn, wanted)
    if company is None:
        raise SystemExit(f"No company with slug '{wanted}'.")
    return dict(company)


def print_status(rows: list[dict], as_json: bool) -> None:
    if as_json:
        print(json.dumps({"companies": rows}, indent=2, ensure_ascii=False))
        return
    if not rows:
        print("No storefront companies.")
        return
    width = max(len(row["company"]) for row in rows)
    print(f"{'store':<{width}}  {'items':>5}  {'last run':<20}  {'last ok':<20}  result")
    for row in rows:
        last_at = (row["last_at"] or "")[:19].replace("T", " ")
        last_ok = (row["last_ok_at"] or "")[:19].replace("T", " ")
        result = row["last_status"]
        if row["last_status"] == "failed":
            result = f"FAILED — {row['last_error']}"
        print(f"{row['company']:<{width}}  {row['items']:>5}  {last_at:<20}  {last_ok:<20}  {result}")


def write_report(path: str, payload: dict) -> None:
    Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def run_all(args) -> int:
    report = sync_all_catalogs(
        apply=args.apply,
        limit=args.limit,
        log=print if not args.json else None,
    )
    payload = report.as_dict()
    if args.report:
        write_report(args.report, payload)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        mode = "applied" if args.apply else "dry run, nothing written"
        for entry in report.companies:
            print(f"  {entry.line()}")
        totals = report.totals()
        print(
            f"\n{report.ok} of {len(report.companies)} storefronts synced"
            f" ({mode}), {report.failed} failed — {report.duration:.1f}s"
        )
        if report.failed:
            print("failed: " + ", ".join(entry.company for entry in report.failed_companies()))
            return 1
    return 1 if report.failed else 0


def run_one(args) -> int:
    init_db()
    with connect() as conn:
        company = resolve_company(conn, args.company)

    try:
        report = sync_catalog(company, apply=args.apply, limit=args.limit, log=print if not args.json else None)
    except SourceError as error:
        print(f"sync failed: {error}", file=sys.stderr)
        print("the catalog is unchanged", file=sys.stderr)
        return 2

    payload = report.as_dict()
    if args.report:
        write_report(args.report, payload)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        mode = "applied" if args.apply else "dry run, nothing written"
        print(f"{company['slug']}: {mode}")
        print(f"  {report.summary()}")
        for note in report.notes:
            print(f"  note: {note}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    parser.add_argument("--company", default="", help="company slug (default: the configured one)")
    parser.add_argument("--all", action="store_true", help="sync every storefront company, one transaction each")
    parser.add_argument("--status", action="store_true", help="print when each storefront last synced, then exit")
    parser.add_argument("--report", default="", help="write the report as JSON to this path")
    parser.add_argument("--limit", type=int, default=None, help="read at most this many item rows")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args()

    if args.all and args.company:
        parser.error("--all covers every storefront; drop --company")
    if args.status:
        if args.apply or args.all or args.company or args.limit:
            parser.error("--status only reads the database; it takes no --apply, --all, --company or --limit")
        init_db()
        with connect() as conn:
            rows = sync_status(conn)
        print_status(rows, args.json)
        return 0

    if args.all:
        init_db()
        return run_all(args)
    return run_one(args)


if __name__ == "__main__":
    raise SystemExit(main())
