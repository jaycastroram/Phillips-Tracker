"""Reconcile a company's catalog against the NetSuite item master.

A catalog row is a *catalog entry*: a person decides what a survey asks and what
a book prints. NetSuite is where the item's identity, name, facets and order
come from. This module reconciles the two, in one direction only: NetSuite
never learns anything from here, and a run never creates, changes or deletes a
record there.

Three rules the whole file is built around:

* **The catalog is the universe, a buy-in is a selection from it.** This is not
  the per-customer Buy In pull. It reads the item master once, keyset-paged,
  and never touches a period or a buy-in record — it only asks which item ids
  those records point at, because a kit sold inside a window belongs in the
  catalog even when it carries no facet.
* **A person's edit wins, per field.** ``survey_items.netsuite_synced_json``
  holds what NetSuite said last run. A field still equal to that follows
  NetSuite; a field that differs was typed by someone and is left alone (and
  counted as overridden). "Reset to NetSuite" is the way back.
* **Retirement is one-way.** An item that went inactive, or whose facets went
  away, is archived once. No run ever reactivates a row — not even one a person
  restored while NetSuite still calls it inactive. The old boot seed's
  resurrect-everything behaviour is the failure this rule exists for.

A company's reconciliation happens in one transaction: a failure mid-run leaves
that catalog exactly as it was, and a dry run rolls back on purpose so it can be
trusted as a preview. ``sync_all_catalogs`` reads the item master once and gives
each storefront its own transaction on top of that scan, so one store's failure
cannot undo another's night.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from catalog_mapping import (
    FACET_FIELDS,
    MappedItem,
    WRITE_FIELDS,
    facet_ids,
    has_any_facet,
    is_inactive,
    map_item,
    text,
)
from config import IS_POSTGRES
from database import connect, execute, utc_now, with_returning
from netsuite import (
    CATEGORY_COLUMN,
    FACET_COLUMNS,
    SORT_COLUMN,
    FacetResolution,
    SourceError,
    SuiteQLClient,
    client_from_env,
    facet_value_ids,
    resolve_facets,
)

PAGE_SIZE = 1000
AUDIT_SHEET = "catalog"
AUDIT_RUN = "catalog_sync"
AUDIT_RUN_FAILED = "catalog_sync_failed"
AUDIT_RETIRED = "catalog_item_archived"
AUDIT_RESET = "catalog_item_reset"
RETIRE_REASON = "netsuite_inactive"
SYSTEM_USER_EMAIL = "netsuite-sync"

@dataclass
class CatalogSyncReport:
    """What a run saw and did. The numbers the CLI prints and the route returns."""

    company: str = ""
    company_id: int = 0
    dry_run: bool = True
    active: int = 0
    scanned: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    overridden: int = 0
    retired: int = 0
    needs_name: int = 0
    label_misses: int = 0
    period_only: int = 0
    excluded: int = 0
    duration: float = 0.0
    # "ok" or "failed". A failed report carries the reason and no counters: the
    # company's catalog is exactly as the last successful run left it.
    status: str = "ok"
    error: str = ""
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        return (
            f"{self.active} active items, {self.scanned} scanned, {self.created} created,"
            f" {self.updated} updated, {self.unchanged} unchanged, {self.overridden} overridden,"
            f" {self.retired} retired, {self.period_only} in a buy-in but facet-less,"
            f" {self.needs_name} need a name, {self.label_misses} unlabelled facet values,"
            f" {self.excluded} not in the catalog, {self.duration:.1f}s"
        )

    def line(self) -> str:
        """One line for a store: the outcome first, then the numbers or the reason."""
        if self.status != "ok":
            return f"{self.company}: FAILED — {self.error}"
        return f"{self.company}: ok — {self.summary()}"


@dataclass
class CatalogSyncAllReport:
    """Every storefront's outcome from one nightly run.

    The item master is read once: the same account, the same rows. What differs
    per company is the catalog the rows are written into, so each company is
    reconciled in its own transaction and one store's failure leaves the others
    exactly as they should be.
    """

    dry_run: bool = True
    started_at: str = ""
    finished_at: str = ""
    duration: float = 0.0
    ok: int = 0
    failed: int = 0
    companies: list[CatalogSyncReport] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def failed_companies(self) -> list[CatalogSyncReport]:
        return [report for report in self.companies if report.status != "ok"]

    def totals(self) -> dict[str, int]:
        """The counters a later reader cares about, summed over what did run."""
        keys = ("active", "created", "updated", "retired")
        return {
            key: sum(getattr(report, key) for report in self.companies if report.status == "ok")
            for key in keys
        }


# ---------------------------------------------------------------------------
# Reading the item master
# ---------------------------------------------------------------------------

def _select_columns(*, with_store_name: bool = True) -> str:
    columns = [
        "i.id AS id",
        "i.itemid AS itemid",
        "i.displayname AS displayname",
        "i.description AS description",
        "i.isinactive AS isinactive",
    ]
    if with_store_name:
        columns.insert(3, "i.storedisplayname AS storedisplayname")
    columns.extend(f"i.{column} AS {column}" for column in FACET_COLUMNS.values())
    columns.append(f"i.{SORT_COLUMN} AS {SORT_COLUMN}")
    columns.append(f"i.{CATEGORY_COLUMN} AS {CATEGORY_COLUMN}")
    return ", ".join(columns)


def _facets_present() -> str:
    return " OR ".join(f"i.{column} IS NOT NULL" for column in FACET_COLUMNS.values())


def read_item_rows(
    client: SuiteQLClient,
    *,
    page_size: int = PAGE_SIZE,
    limit: int | None = None,
    log: Any = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Every item worth looking at, one keyset page at a time.

    The scan covers every **active** item (that is how the excluded count is
    honest) plus any **inactive** item still carrying facets (that is how a
    deactivation gets seen). Never an ``IN`` list of ids: 500 of those already
    answered with a 500 from this account. Never ``OFFSET``: SuiteQL ignores it,
    and a page-2 request returns page 1 forever.

    Returns (rows, complete). ``complete`` is False when ``limit`` stopped the
    scan early, which is the one case where "the item did not appear" must not
    be read as "the item is gone".
    """
    with_store_name = True
    rows: list[dict[str, Any]] = []
    last = 0
    while True:
        statement = (
            f"SELECT {_select_columns(with_store_name=with_store_name)} FROM item i"
            f" WHERE i.id > {int(last)} AND (i.isinactive = 'F' OR {_facets_present()})"
            f" ORDER BY i.id FETCH FIRST {int(page_size)} ROWS ONLY"
        )
        try:
            page, _ = client.query(statement, limit=page_size)
        except SourceError as error:
            # A different NetSuite account (or an older one) may not expose the
            # store display name. Drop that one column and keep the ladder.
            if with_store_name and "storedisplayname" in str(error).lower():
                if log:
                    log("storedisplayname is not a field in this account; using the ladder")
                with_store_name = False
                continue
            raise
        if not page:
            break
        rows.extend(page)
        if log and len(rows) % 10000 < page_size:
            log(f"{len(rows)} items read")
        last = int(str(page[-1].get("id")))
        if limit is not None and len(rows) >= limit:
            rows = rows[:limit]
            return rows, False
        if len(page) < page_size:
            break
    return rows, True


BUY_IN_PERIOD_ITEM = "customrecord_ag_buy_in_period_item"
PERIOD_ITEM_COLUMN = "custrecord_ag_buy_in_period_item_id"


@dataclass
class Scan:
    """What the item master said, split into the sets the rules need."""

    candidates: list[dict[str, Any]]
    inactive_ids: set[str]
    excluded: int
    period_only: int
    active: int
    rows_read: int
    seen: set[str]
    complete: bool


def read_period_item_ids(client: Any, page_size: int = 500) -> set[str]:
    """Every item id any buy-in period row points at, deduplicated here.

    SuiteQL refused ``DISTINCT`` and ``GROUP BY`` on this record in the live
    read, so the rows are paged by id and deduplicated in Python. 564 rows in
    this account: one page, one query, no ``IN`` list.
    """
    ids: set[str] = set()
    last = 0
    while True:
        statement = (
            f"SELECT id, {PERIOD_ITEM_COLUMN} AS item_id FROM {BUY_IN_PERIOD_ITEM}"
            f" WHERE id > {int(last)} ORDER BY id FETCH FIRST {int(page_size)} ROWS ONLY"
        )
        page, _ = client.query(statement, limit=page_size)
        if not page:
            break
        for row in page:
            value = text(row.get("item_id") or row.get(PERIOD_ITEM_COLUMN))
            if value.isdigit():
                ids.add(value)
        last = int(str(page[-1].get("id")))
        if len(page) < page_size:
            break
    return ids


def fetch_items_by_id(client: Any, ids: list[str], *, batch: int = 40) -> list[dict[str, Any]]:
    """Item rows for these ids, batched. 40 at a time: 500 ids already 500'd."""
    rows: list[dict[str, Any]] = []
    for start in range(0, len(ids), batch):
        chunk = [value for value in ids[start : start + batch] if value.isdigit()]
        if not chunk:
            continue
        page = client.query_all(
            f"SELECT {_select_columns()} FROM item i WHERE i.id IN ({', '.join(chunk)})",
            limit=len(chunk) + 5,
        )
        rows.extend(page)
    return rows


def _scan(
    client: SuiteQLClient, limit: int | None, log: Any = None, page_size: int = PAGE_SIZE
) -> Scan:
    """Read the item master and work out what belongs to the catalog.

    The catalog is the union of two sets:

    * an active item carrying at least one facet, and
    * an item any buy-in period row points at — a kit or assembly sold inside a
      real window often carries no facet and is still part of the buy-in
      universe, so a catalog that cannot represent it is the wrong catalog.

    An inactive item is never written but is remembered, because a catalog row
    for it must be retired. An active item in neither set is excluded, so
    ``excluded`` keeps meaning "not catalog".
    """
    rows, complete = read_item_rows(client, limit=limit, page_size=page_size, log=log)
    period_ids = read_period_item_ids(client)
    candidates: list[dict[str, Any]] = []
    inactive_ids: set[str] = set()
    scanned: set[str] = set()
    no_facet_active: list[tuple[str, dict[str, Any]]] = []
    for row in rows:
        internal_id = text(row.get("id"))
        scanned.add(internal_id)
        if is_inactive(row):
            if has_any_facet(row) or internal_id in period_ids:
                inactive_ids.add(internal_id)
            continue
        if has_any_facet(row):
            candidates.append(row)
        else:
            no_facet_active.append((internal_id, row))

    period_only = 0
    excluded = 0
    for internal_id, row in no_facet_active:
        if internal_id in period_ids:
            candidates.append(row)
            period_only += 1
        else:
            excluded += 1

    # A period item can sit outside the scan: inactive, or past a --limit cut.
    # Read those by id so both the boundary and retirement see the whole set.
    missing = [value for value in sorted(period_ids) if value not in scanned]
    for row in fetch_items_by_id(client, missing):
        internal_id = text(row.get("id"))
        if not internal_id:
            continue
        if is_inactive(row):
            inactive_ids.add(internal_id)
        else:
            candidates.append(row)
            period_only += 1

    return Scan(
        candidates=candidates,
        inactive_ids=inactive_ids,
        excluded=excluded,
        period_only=period_only,
        active=sum(1 for row in rows if not is_inactive(row)),
        rows_read=len(rows),
        # The union of the two catalog sets: what a run keeps, as opposed to
        # every row it happened to read.
        seen={text(row.get("id")) for row in candidates} | period_ids,
        complete=complete,
    )


# ---------------------------------------------------------------------------
# The per-field rule
# ---------------------------------------------------------------------------

def same_value(current: Any, incoming: Any) -> bool:
    """Stored and incoming compare as text; 0 and '' and False are the same nothing."""
    if isinstance(current, bool) or isinstance(incoming, bool):
        return bool(current) == bool(incoming)
    if isinstance(current, (int, float)) and isinstance(incoming, (int, float)):
        return float(current) == float(incoming)
    return text(current) == text(incoming)


def decide(field_name: str, incoming: Any, current: Any, snapshot: dict[str, Any] | None) -> str:
    """'write', 'unchanged' or 'overridden' for one field.

    No snapshot means the first run for this row: everything follows NetSuite.
    A stored value equal to the snapshot still follows NetSuite. Anything else
    was typed by a person and is left alone.
    """
    if snapshot is None or field_name not in snapshot:
        return "unchanged" if same_value(current, incoming) else "write"
    if same_value(current, snapshot[field_name]):
        return "unchanged" if same_value(current, incoming) else "write"
    return "unchanged" if same_value(current, incoming) else "overridden"


def parse_snapshot(raw: Any) -> dict[str, Any] | None:
    """The last-synced values, or None when this row has never been synced."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw if isinstance(raw, str) else str(raw))
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _audit(
    conn: Any,
    company_id: int,
    action: str,
    *,
    item_id: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    user_email: str = SYSTEM_USER_EMAIL,
) -> None:
    """An audit row without a user: a run may be a cron job, not a person."""
    execute(
        conn,
        "INSERT INTO audit_logs (company_id, user_id, user_email, action, sheet, item_id,"
        " before_json, after_json) VALUES (?, NULL, ?, ?, ?, ?, ?, ?)",
        (
            company_id,
            user_email,
            action,
            AUDIT_SHEET,
            item_id,
            json.dumps(before, default=str) if before is not None else None,
            json.dumps(after, default=str) if after is not None else None,
        ),
    )


def _row_active(row: Any) -> bool:
    value = row["is_active"]
    return bool(value)


def _active_value(active: bool) -> Any:
    """``is_active`` is BOOLEAN on Postgres and INTEGER on SQLite."""
    return active if IS_POSTGRES else (1 if active else 0)


def _existing_rows(conn: Any, company_id: int) -> tuple[dict[str, Any], list[Any]]:
    rows = execute(conn, "SELECT * FROM survey_items WHERE company_id = ? ORDER BY id", (company_id,)).fetchall()
    by_netsuite_id: dict[str, Any] = {}
    for row in rows:
        key = text(row["netsuite_item_id"])
        if key and key not in by_netsuite_id:
            by_netsuite_id[key] = row
    return by_netsuite_id, rows


def _create_row(conn: Any, company_id: int, item: MappedItem, now: Any) -> int:
    fields = item.fields
    sql = with_returning(
        """
        INSERT INTO survey_items (
            company_id, item_name, brand, channel, product_type, key_program,
            item_description, sort_order, netsuite_item_id, netsuite_item_number,
            netsuite_synced_json, needs_name, in_survey, in_buy_book, is_active,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
        """
    )
    cursor = execute(
        conn,
        sql,
        (
            company_id,
            item.name,
            fields.get("brand", ""),
            fields.get("channel", ""),
            fields.get("product_type", ""),
            fields.get("key_program", ""),
            fields.get("item_description", ""),
            int(fields.get("sort_order", 0)),
            item.netsuite_item_id,
            fields.get("netsuite_item_number", ""),
            json.dumps(item.snapshot, ensure_ascii=False, default=str),
            1 if item.needs_name else 0,
            _active_value(True),
            now,
            now,
        ),
    )
    if IS_POSTGRES:
        row = cursor.fetchone()
        return int(row["id"])
    return int(cursor.lastrowid)


def _apply_existing(
    conn: Any, row: Any, item: MappedItem, now: Any
) -> tuple[bool, int, bool]:
    """(wrote, overridden_fields, needs_name_after) for one existing row."""
    snapshot = parse_snapshot(row["netsuite_synced_json"])
    changes: dict[str, Any] = {}
    overridden = 0
    for name in WRITE_FIELDS:
        if name not in item.fields:
            continue
        decision = decide(name, item.fields[name], row[name], snapshot)
        if decision == "write":
            changes[name] = item.fields[name]
        elif decision == "overridden":
            overridden += 1

    # The flag follows the name that the row actually ends the run with: a
    # person who named the row themselves has a named row, whatever NetSuite
    # says, and a row still holding the ``Item <id>`` placeholder is flagged.
    if item.needs_name:
        final_name = changes.get("item_name", row["item_name"])
        needs_name = 1 if same_value(final_name, item.name) else 0
    else:
        needs_name = 0
    current_flag = int(row["needs_name"] or 0) if _has_column(row, "needs_name") else 0
    if needs_name != current_flag:
        changes["needs_name"] = needs_name

    wrote = bool(changes)
    if wrote:
        assignments = ", ".join(f"{name} = ?" for name in changes)
        execute(
            conn,
            f"UPDATE survey_items SET {assignments}, netsuite_synced_json = ?, updated_at = ? WHERE id = ?",
            (*changes.values(), json.dumps(item.snapshot, ensure_ascii=False, default=str), now, row["id"]),
        )
    else:
        # The snapshot moves even when nothing was written: it is what NetSuite
        # said last run, which is what the next run's override test compares to.
        execute(
            conn,
            "UPDATE survey_items SET netsuite_synced_json = ? WHERE id = ?",
            (json.dumps(item.snapshot, ensure_ascii=False, default=str), row["id"]),
        )
    return wrote, overridden, needs_name


def _has_column(row: Any, name: str) -> bool:
    try:
        return name in row.keys()
    except AttributeError:
        return name in row


def _retire(conn: Any, company_id: int, rows: list[Any], reason: str, now: Any) -> int:
    """Archive rows once. Never deletes, never reactivates."""
    retired = 0
    for row in rows:
        if not _row_active(row):
            continue
        execute(
            conn,
            "UPDATE survey_items SET is_active = ?, archived_at = ?, updated_at = ? WHERE id = ?",
            (_active_value(False), now, now, row["id"]),
        )
        _audit(
            conn,
            company_id,
            AUDIT_RETIRED,
            item_id=int(row["id"]),
            before={"is_active": True, "netsuite_item_id": row["netsuite_item_id"]},
            after={
                "is_active": False,
                "archived_at": now,
                "reason": reason,
                "netsuite_item_id": row["netsuite_item_id"],
            },
        )
        retired += 1
    return retired


def _reconcile_company(
    conn: Any,
    company: Any,
    scan: Scan,
    source: Any,
    *,
    started: float,
    apply: bool,
    user_email: str,
) -> CatalogSyncReport:
    """Write one company's catalog from an item-master scan. No commit here.

    The caller owns the transaction: a nightly run commits (or rolls back) each
    company on its own, so a failure in store number 20 cannot undo stores 1-19.
    """
    company = dict(company)
    company_id = int(company["id"])
    report = CatalogSyncReport(
        company=str(company.get("slug") or company_id),
        company_id=company_id,
        dry_run=not apply,
    )
    candidates = scan.candidates
    report.active = scan.active
    report.scanned = scan.rows_read
    report.excluded = scan.excluded
    report.period_only = scan.period_only
    if not candidates:
        raise SourceError(
            "NetSuite returned no facet-bearing active items; refusing to treat an empty"
            " read as an empty catalog"
        )

    now = utc_now()
    resolution = resolve_facets(conn, source, company_id, facet_value_ids(candidates))
    report.label_misses = _label_misses(candidates, resolution)

    existing, all_rows = _existing_rows(conn, company_id)
    synced_at = now.isoformat()
    for row in candidates:
        item = map_item(row, resolution, synced_at)
        current = existing.get(item.netsuite_item_id)
        if current is None:
            _create_row(conn, company_id, item, now)
            report.created += 1
            report.needs_name += 1 if item.needs_name else 0
            continue
        wrote, overridden, needs_name = _apply_existing(conn, current, item, now)
        report.overridden += overridden
        report.needs_name += needs_name
        if wrote:
            report.updated += 1
        else:
            report.unchanged += 1

    report.retired = _retire_missing(
        conn,
        company_id,
        all_rows,
        seen=scan.seen,
        inactive_ids=scan.inactive_ids,
        complete=scan.complete,
        now=now,
    )
    if not scan.complete:
        report.notes.append(
            "partial scan (--limit): items that did not appear were not retired"
        )
    report.duration = round(time.monotonic() - started, 2)
    _audit(conn, company_id, AUDIT_RUN, after=report.as_dict(), user_email=user_email)
    return report


def sync_catalog(
    company: Any,
    *,
    client: SuiteQLClient | None = None,
    apply: bool = False,
    limit: int | None = None,
    page_size: int = PAGE_SIZE,
    user_email: str = SYSTEM_USER_EMAIL,
    log: Any = None,
) -> CatalogSyncReport:
    """Read the item master once and reconcile the company's catalog.

    ``apply=False`` is a preview that runs the whole reconciliation inside a
    transaction and rolls it back, so the preview cannot drift from the real
    thing. ``limit`` caps how many item rows are read; it also disables
    retirement-on-vanishing, because a partial scan cannot prove an item is
    gone.
    """
    started = time.monotonic()
    source = client or client_from_env()

    conn = connect()
    try:
        scan = _scan(source, limit, log=log, page_size=page_size)
        report = _reconcile_company(
            conn, company, scan, source, started=started, apply=apply, user_email=user_email
        )
        if apply:
            conn.commit()
        else:
            conn.rollback()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return report


def storefront_companies(conn: Any) -> list[Any]:
    """Every company that answers a storefront, in a stable order.

    ``is_active`` is what the public route checks before it serves a store, so
    it is the definition used here too: an inactive company has no storefront to
    keep a catalog for. A blank slug has no address either.
    """
    return execute(
        conn,
        "SELECT * FROM companies WHERE is_active = ? AND trim(slug) <> '' ORDER BY name ASC, id ASC",
        (True,),
    ).fetchall()


def _failed_report(company: Any, *, apply: bool, started: float, error: Any) -> CatalogSyncReport:
    """A company's outcome when the run could not reconcile it at all."""
    company = dict(company)
    return CatalogSyncReport(
        company=str(company.get("slug") or company.get("id") or ""),
        company_id=int(company["id"]),
        dry_run=not apply,
        duration=round(time.monotonic() - started, 2),
        status="failed",
        error=str(error),
    )


def record_failure(company_id: int, error: Any, *, user_email: str = SYSTEM_USER_EMAIL) -> None:
    """Commit a failed attempt as its own audit row.

    The reconciliation transaction is rolled back on failure — that is what
    keeps a store's catalog intact — so the failure cannot ride in the run's
    audit row. It gets its own connection and its own commit, which is what
    makes a bad night visible to `last_run` and `sync_status`.
    """
    conn = connect()
    try:
        _audit(
            conn,
            int(company_id),
            AUDIT_RUN_FAILED,
            after={"error": str(error), "at": utc_now().isoformat()},
            user_email=user_email,
        )
        conn.commit()
    finally:
        conn.close()


def sync_all_catalogs(
    companies: list[Any] | None = None,
    *,
    client: SuiteQLClient | None = None,
    apply: bool = False,
    limit: int | None = None,
    page_size: int = PAGE_SIZE,
    user_email: str = SYSTEM_USER_EMAIL,
    log: Any = None,
) -> CatalogSyncAllReport:
    """Reconcile every storefront's catalog from one read of the item master.

    ``companies`` defaults to every active company with a slug. The scan happens
    once — it is the same NetSuite account either way — and each company is then
    written in its own transaction. A company that raises is recorded as failed
    and the run carries on: a broken store must not cost the other 50 theirs.
    """
    started = time.monotonic()
    result = CatalogSyncAllReport(dry_run=not apply, started_at=utc_now().isoformat())

    if companies is None:
        with connect() as conn:
            companies = storefront_companies(conn)
    companies = [dict(company) for company in companies]

    scan: Scan | None = None
    scan_error: Exception | None = None
    source: Any = client
    try:
        source = client or client_from_env()
        scan = _scan(source, limit, log=log, page_size=page_size)
    except Exception as error:  # no client or no read: no company can sync
        scan_error = error

    for company in companies:
        company_started = time.monotonic()
        if scan_error is not None or scan is None:
            report = _failed_report(company, apply=apply, started=company_started, error=scan_error)
            result.companies.append(report)
            if apply:
                try:
                    record_failure(report.company_id, scan_error, user_email=user_email)
                except Exception:
                    pass
            continue

        conn = connect()
        failure: Exception | None = None
        try:
            report = _reconcile_company(
                conn, company, scan, source,
                started=company_started, apply=apply, user_email=user_email,
            )
            if apply:
                conn.commit()
            else:
                conn.rollback()
        except Exception as error:
            try:
                conn.rollback()
            except Exception:
                pass  # a dead connection is why this store failed; the run goes on
            report = _failed_report(company, apply=apply, started=company_started, error=error)
            failure = error
        finally:
            conn.close()
        if failure is not None and apply:
            # Its own connection, after the write transaction is gone, so the
            # record cannot be rolled back with the run it describes.
            try:
                record_failure(report.company_id, failure, user_email=user_email)
            except Exception:
                pass
        result.companies.append(report)

    result.ok = sum(1 for report in result.companies if report.status == "ok")
    result.failed = sum(1 for report in result.companies if report.status != "ok")
    result.finished_at = utc_now().isoformat()
    result.duration = round(time.monotonic() - started, 2)
    return result


def _last_audit(conn: Any, company_id: int, actions: tuple[str, ...]) -> Any:
    placeholders = ", ".join("?" for _ in actions)
    return execute(
        conn,
        f"SELECT * FROM audit_logs WHERE company_id = ? AND action IN ({placeholders})"
        " ORDER BY created_at DESC, id DESC LIMIT 1",
        (company_id, *actions),
    ).fetchone()


def _stamp(row: Any, column: str) -> str:
    if row is None:
        return ""
    value = row[column]
    return str(value) if value else ""


def sync_status(conn: Any) -> list[dict[str, Any]]:
    """One line per storefront: when it last synced, and whether it worked.

    This is what a person reads to answer "is Phillips current, and did last
    night's run fail anywhere?". It reads the audit trail only — no NetSuite, no
    network — and it lists a store whose last attempt failed as failed rather
    than showing the older success.
    """
    rows = []
    for company in storefront_companies(conn):
        company_id = int(company["id"])
        ok_row = _last_audit(conn, company_id, (AUDIT_RUN,))
        failed_row = _last_audit(conn, company_id, (AUDIT_RUN_FAILED,))
        last = _last_audit(conn, company_id, (AUDIT_RUN, AUDIT_RUN_FAILED))
        report: dict[str, Any] = {}
        if last is not None:
            try:
                report = json.loads(last["after_json"] or "{}")
            except (TypeError, ValueError):
                report = {}
        items = execute(
            conn,
            "SELECT COUNT(*) AS n FROM survey_items WHERE company_id = ? AND is_active = ?",
            (company_id, True),
        ).fetchone()
        rows.append(
            {
                "company": str(company["slug"]),
                "company_id": company_id,
                "name": str(company["name"]),
                "items": int(items["n"] if items is not None else 0),
                "last_status": (
                    "failed" if last is not None and last["action"] == AUDIT_RUN_FAILED
                    else "ok" if last is not None
                    else "never"
                ),
                # Postgres hands back a datetime, SQLite a string: one shape out.
                "last_at": _stamp(last, "created_at"),
                "last_error": report.get("error", "") if last is not None else "",
                "last_ok_at": _stamp(ok_row, "created_at"),
                "last_failed_at": _stamp(failed_row, "created_at"),
            }
        )
    return rows



def _label_misses(candidates: Iterable[dict[str, Any]], resolution: FacetResolution) -> int:
    """Facet cells that carried a list id but resolved to no label.

    Counted, never printed as a number: a facet field blank in the catalog is
    honest, an id in a brand column is not.
    """
    misses = 0
    for row in candidates:
        ids = facet_ids(row)
        for facet in FACET_FIELDS:
            if ids.get(facet) and not resolution.label(facet, ids.get(facet)):
                misses += 1
    return misses


def _retire_missing(
    conn: Any,
    company_id: int,
    rows: list[Any],
    *,
    seen: set[str],
    inactive_ids: set[str],
    complete: bool,
    now: Any,
) -> int:
    """The one-way door: archive what NetSuite no longer offers as an item.

    Retirement follows the union of the two catalog sets. An item that loses its
    facets but still appears in a buy-in period is not gone — it stays. Out of
    both sets, or ``isinactive``, it is archived once.

    Only rows this sync owns — a non-empty snapshot — are candidates. A row a
    person typed (or one the tracker link created) has no snapshot and is not
    in the sync's hands, so a coincidental NetSuite id cannot cost it its
    place. An empty scan is refused before this runs, so a bad night cannot
    archive the catalog.
    """
    doomed = []
    for row in rows:
        netsuite_id = text(row["netsuite_item_id"])
        if not netsuite_id or parse_snapshot(row["netsuite_synced_json"]) is None:
            continue
        if netsuite_id in inactive_ids:
            doomed.append(row)
        elif complete and netsuite_id not in seen:
            doomed.append(row)
    return _retire(conn, company_id, doomed, RETIRE_REASON, now)


def reset_to_netsuite(conn: Any, row: Any, *, user_email: str = SYSTEM_USER_EMAIL) -> dict[str, Any]:
    """Write the last-synced values back onto one row. The way out of an override."""
    snapshot = parse_snapshot(row["netsuite_synced_json"])
    if snapshot is None:
        raise SourceError("this item has no NetSuite snapshot to restore")
    restored: dict[str, Any] = {}
    for name in WRITE_FIELDS:
        if name in snapshot:
            restored[name] = snapshot[name]
    if not restored:
        raise SourceError("the NetSuite snapshot holds no catalog fields")
    assignments = ", ".join(f"{name} = ?" for name in restored)
    now = utc_now()
    execute(
        conn,
        f"UPDATE survey_items SET {assignments}, updated_at = ? WHERE id = ?",
        (*restored.values(), now, row["id"]),
    )
    _audit(
        conn,
        int(row["company_id"]),
        AUDIT_RESET,
        item_id=int(row["id"]),
        before={name: row[name] for name in restored},
        after=restored,
        user_email=user_email,
    )
    return restored


def last_run(conn: Any, company_id: int) -> dict[str, Any] | None:
    """The newest sync attempt for this company, as the report it recorded.

    A failed attempt is the newest attempt: showing the old success above the
    item list while last night's run failed is the lie this avoids.
    """
    row = _last_audit(conn, company_id, (AUDIT_RUN, AUDIT_RUN_FAILED))
    if row is None:
        return None
    try:
        report = json.loads(row["after_json"] or "{}")
    except (TypeError, ValueError):
        report = {}
    return {
        "created_at": row["created_at"],
        "user_email": row["user_email"],
        "status": "failed" if row["action"] == AUDIT_RUN_FAILED else "ok",
        "error": report.get("error", "") if row["action"] == AUDIT_RUN_FAILED else "",
        "report": report,
    }
