import { useCallback, useEffect, useState } from 'react'
import { DEFAULT_GROUPING } from '../buyBookGrouping'
import { withCompanyQuery } from '../utils/adminCompany'
import type { SurveyItem } from '../types'

type Props = {
  apiFetch: (path: string, options?: RequestInit) => Promise<Response>
  // The company the page is showing. The PDF has to be the same one, so it
  // travels in the body (the route takes no query parameters).
  companyId?: number | null
  // Sync and Reset are admin routes. A viewer may open this page, so the
  // controls are hidden rather than shown to answer 403.
  isAdmin?: boolean
}

/**
 * The Buy Book's operations screen: the catalog's NetSuite reconciliation, the
 * public book link and the PDF download.
 *
 * The book itself - grouping, page breaks, which items print - lives on the
 * public print page now, so this screen only keeps the parts operations needs.
 * Nothing here writes a layout: the book and its PDF read the print page's own
 * defaults.
 */
export function CatalogPage({ apiFetch, companyId, isAdmin = false }: Props) {
  const [items, setItems] = useState<SurveyItem[]>([])
  const [bookLink, setBookLink] = useState('')
  const [linkBusy, setLinkBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const scoped = useCallback(
    (path: string) => (companyId == null ? path : withCompanyQuery(path, companyId)),
    [companyId],
  )

  const loadItems = useCallback(
    () =>
      apiFetch(scoped('/admin/catalog/items'))
        .then((res) => {
          if (!res.ok) throw new Error('Unable to load the catalog.')
          return res.json()
        })
        .then((data) => {
          setItems(data.items || [])
          setError('')
        })
        .catch((err: unknown) => {
          setError(err instanceof Error ? err.message : 'Unable to load the catalog.')
        })
        .finally(() => setLoading(false)),
    [apiFetch, scoped],
  )

  useEffect(() => {
    void loadItems()
  }, [loadItems])

  useEffect(() => {
    apiFetch('/admin/buy-book-link')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data?.path) setBookLink(data.path)
      })
      .catch(() => undefined)
  }, [apiFetch])

  async function replaceBookLink() {
    setLinkBusy(true)
    try {
      const res = await apiFetch('/admin/buy-book-link/rotate', { method: 'POST' })
      if (!res.ok) throw new Error('Unable to replace the link.')
      const data = await res.json()
      setBookLink(data.path)
      setMessage('New public book link created; the old one stopped working.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to replace the link.')
    } finally {
      setLinkBusy(false)
    }
  }

  async function resetItem(item: SurveyItem) {
    setMessage('')
    setError('')
    try {
      const res = await apiFetch(`/admin/catalog/items/${item.id}/reset`, { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Unable to reset this item.')
      setMessage(`${data.item?.item_name ?? item.item_name} follows NetSuite again.`)
      await loadItems()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to reset this item.')
    }
  }

  return (
    <section className="catalog-page">
      {error && <div className="error">{error}</div>}
      {message && <div className="success">{message}</div>}

      <div className="table-card">
        <h2>Buy Book</h2>
        <p>
          The book groups, breaks and prints from the public buy book page, per storefront. This
          screen keeps what operations needs around it: the catalog sync, the public link and the
          PDF.
        </p>
        <div className="buy-book-link-row">
          <input readOnly value={bookLink} aria-label="Public buy book link" />
          <button
            type="button"
            onClick={() => navigator.clipboard?.writeText(window.location.origin + bookLink)}
          >
            Copy
          </button>
          <button
            type="button"
            onClick={() => window.open(window.location.origin + bookLink, '_blank', 'noopener')}
          >
            Open
          </button>
          <button type="button" disabled={linkBusy} onClick={replaceBookLink}>
            Replace
          </button>
        </div>
        <p className="catalog-note">
          Read-only with no sign-in: anyone holding this link can open the book, tick items and
          print. Replace it if it has travelled too far.
        </p>
      </div>

      {isAdmin && (
        <>
          <CatalogSyncPanel apiFetch={apiFetch} onDone={loadItems} />
          <DownloadBookButton apiFetch={apiFetch} companyId={companyId} />
        </>
      )}

      <div className="table-card">
        <div className="table-tools">
          <span>{loading ? 'Loading catalog…' : `${items.length} catalog items`}</span>
          <button
            type="button"
            onClick={() => {
              setLoading(true)
              void loadItems()
            }}
          >
            Refresh
          </button>
        </div>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Item</th>
                <th>Brand</th>
                <th>Channel</th>
                <th>Product type</th>
                <th>Price</th>
                {isAdmin && <th>NetSuite</th>}
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <strong>{item.item_name}</strong>
                    {item.netsuite_item_number && (
                      <p className="catalog-item-number">{item.netsuite_item_number}</p>
                    )}
                  </td>
                  <td>{item.brand}</td>
                  <td>{item.channel}</td>
                  <td>{item.product_type}</td>
                  <td>{item.price}</td>
                  {isAdmin && (
                    <td>
                      {item.netsuite_synced ? (
                        <button
                          className="secondary-button catalog-reset"
                          type="button"
                          title={
                            item.needs_name
                              ? 'This item still has no NetSuite name to take.'
                              : 'Write the last-synced NetSuite values back onto this item.'
                          }
                          onClick={() => resetItem(item)}
                        >
                          Reset to NetSuite{item.needs_name ? ' (no name)' : ''}
                        </button>
                      ) : item.needs_name ? (
                        <span className="catalog-needs-name">Needs a name</span>
                      ) : null}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  )
}

type SyncReport = {
  scanned: number
  created: number
  updated: number
  unchanged: number
  overridden: number
  retired: number
  needs_name: number
  label_misses: number
  excluded: number
  duration: number
  dry_run: boolean
}

type LastRun = {
  created_at: string
  user_email: string
  report: SyncReport
}

/** The catalog's NetSuite reconciliation: on demand, read-only, one company. */
function CatalogSyncPanel({ apiFetch, onDone }: { apiFetch: Props['apiFetch']; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [last, setLast] = useState<LastRun | null>(null)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')

  const loadLast = useCallback(
    () =>
      apiFetch('/admin/catalog/sync')
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (data) setLast(data.last_run ?? null)
        })
        .catch(() => undefined),
    [apiFetch],
  )

  useEffect(() => {
    void loadLast()
  }, [loadLast])

  async function run() {
    setBusy(true)
    setError('')
    setNote('')
    try {
      const res = await apiFetch('/admin/catalog/sync', { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'The NetSuite sync failed.')
      const report: SyncReport = data.report
      setNote(
        `Synced: ${report.scanned} items scanned, ${report.created} created, ` +
          `${report.updated} updated, ${report.unchanged} unchanged, ` +
          `${report.overridden} overridden, ${report.retired} retired, ` +
          `${report.needs_name} without a name, ${report.label_misses} unlabelled facet values ` +
          `(${report.duration.toFixed(1)}s).`,
      )
      await loadLast()
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The NetSuite sync failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="catalog-card catalog-sync">
      <h2>Catalog sync</h2>
      <p>
        Reconcile the catalog against the NetSuite item master: names, facets, description and
        sort order follow NetSuite, a value someone edited here stays edited. Read-only — nothing
        is written back to NetSuite.
      </p>
      <button type="button" className="secondary-action" onClick={run} disabled={busy}>
        {busy ? 'Syncing…' : 'Sync from NetSuite'}
      </button>
      {last ? (
        <p className="catalog-sync-last">
          Last run {new Date(last.created_at).toLocaleString()} by {last.user_email}:{' '}
          {last.report.created} created, {last.report.updated} updated, {last.report.retired} retired.
        </p>
      ) : (
        <p className="catalog-sync-last">Never run from NetSuite.</p>
      )}
      {note && <div className="success">{note}</div>}
      {error && <div className="error">{error}</div>}
    </div>
  )
}

type BookPeriod = {
  id: string
  name: string
  starts_on: string
  ends_on: string
  item_count: number
}

/** The stack the print page opens with: Brand -> Channel -> Product Type, no break. */
const PAGE_STACK = DEFAULT_GROUPING.map((row) => ({ field: row.field, new_page: false }))

/**
 * The book as a PDF, built for one buy-in period.
 *
 * The server renders the same period membership and the same stack the print
 * page uses. A book always names a period: the company's catalog can be
 * thousands of items, and the route refuses to render it unchunked.
 */
function DownloadBookButton({ apiFetch, companyId }: Props) {
  const [periods, setPeriods] = useState<BookPeriod[]>([])
  const [periodId, setPeriodId] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const loadPeriods = useCallback(
    () =>
      apiFetch(companyId == null ? '/admin/buy-book/periods' : withCompanyQuery('/admin/buy-book/periods', companyId))
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (!data) return
          const list: BookPeriod[] = data.periods || []
          setPeriods(list)
          setPeriodId((current) => current || data.selected_period_id || list[0]?.id || '')
        })
        .catch(() => undefined)
        .finally(() => setLoading(false)),
    [apiFetch, companyId],
  )

  useEffect(() => {
    void loadPeriods()
  }, [loadPeriods])

  const period = periods.find((entry) => entry.id === periodId) || null

  async function download() {
    if (!period) return
    setBusy(true)
    setError('')
    try {
      const body = {
        ...(companyId == null ? {} : { company_id: companyId }),
        buy_in_period: period.id,
        page_break_layers: PAGE_STACK,
        tz_offset_minutes: -new Date().getTimezoneOffset(),
      }
      const res = await apiFetch('/admin/buy-book/pdf', { method: 'POST', body: JSON.stringify(body) })
      if (!res.ok) {
        const detail = await res.json().catch(() => ({}))
        throw new Error(detail.detail || 'Unable to build the Buy Book PDF.')
      }
      const blob = await res.blob()
      const disposition = res.headers.get('Content-Disposition') || ''
      const filename = /filename="([^"]+)"/.exec(disposition)?.[1] || 'buy-book.pdf'
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = filename
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(link.href)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to build the Buy Book PDF.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="catalog-card">
      <h2>Buy Book PDF</h2>
      <p>
        One buy-in period, in the order and headings the print page draws. Pick the period the
        book is for; a whole catalog is not a book.
      </p>
      <div className="catalog-pdf-row">
        <label htmlFor="catalog-book-period">Buy-in period</label>
        <select
          id="catalog-book-period"
          value={periodId}
          disabled={loading || periods.length === 0 || busy}
          onChange={(event) => setPeriodId(event.target.value)}
        >
          {periods.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry.name} ({entry.item_count} item{entry.item_count === 1 ? '' : 's'})
            </option>
          ))}
        </select>
        <button
          type="button"
          className="secondary-action"
          onClick={download}
          disabled={busy || loading || !period || period.item_count === 0}
        >
          {busy ? 'Building PDF…' : 'Download PDF'}
        </button>
      </div>
      {!loading && periods.length === 0 && (
        <p className="catalog-note">
          This company has no buy-in periods in the exports yet, so there is no book to build.
        </p>
      )}
      {!loading && period !== null && period.item_count === 0 && (
        <p className="catalog-note">This period has no items for this company yet, so there is no book to build.</p>
      )}
      {error && <div className="error">{error}</div>}
    </div>
  )
}
