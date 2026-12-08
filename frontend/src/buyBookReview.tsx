import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import type { BuyBookPeriod, SurveyItem } from './types'
import {
  BOOK_FACET_FIELDS,
  DEFAULT_GROUPING,
  buildBook,
  facetLabelOf,
  facetOptions,
  matchesSearch,
  printPages as buildPrintPages,
  type BookFacetField,
  type BookFilters,
  type PageBreakField,
} from './buyBookGrouping'
import { readBuyBookPrefs, writeBuyBookPrefs } from './buyBookPrefs'
import './buyBookReview.css'

type Props = {
  companyName?: string
  /** The storefront the page belongs to; the arrangement is remembered per one. */
  companySlug?: string
  surveyItems: SurveyItem[]
  surveyLoading: boolean
  surveyError: string
  surveyQuery: string
  selectedSurveyItemIds: number[]
  setSurveyQuery: (value: string) => void
  setSelectedSurveyItemIds: (itemIds: number[]) => void
  toggleSurveyItem: (itemId: number) => void
  surveyPeriods: BuyBookPeriod[]
  surveyPeriodId: string
  surveyFilterResetToken: number
  onSurveyPeriodChange: (periodId: string) => void
  surveyMessage: string
}

const DEFAULT_STACK = DEFAULT_GROUPING.map((row) => row.field)

function periodOptionLabel(period: BuyBookPeriod) {
  const count = period.item_count === 1 ? '1 item' : `${period.item_count} items`
  return `${period.name} (${count})`
}

/** The export's description opens with the item's own name ("Phillips - Kamora
 * Bar Mat NEXT PRICE BREAK: ..."): the title above already says it, so the
 * printed copy starts at the specs. Punctuation differences ("Button Up - S"
 * vs "Button Up S") are folded away, and a name that is only the start of a
 * longer word ("Bar Mat" in "Bar Mats") is left alone. */
function stripLeadingName(body: string, title: string): string {
  const fold = (value: string) => value.toLowerCase().replace(/[^a-z0-9]/g, '')
  const target = fold(title)
  if (!target) return body
  let seen = ''
  for (let index = 0; index < body.length; index += 1) {
    const char = body[index].toLowerCase()
    if (/[a-z0-9]/.test(char)) seen += char
    if (seen === target) {
      if (/[a-z0-9]/i.test(body[index + 1] ?? '')) return body
      return body.slice(index + 1).replace(/^[\s:,\u2013\u2014-]+/, '').trim()
    }
    if (!target.startsWith(seen)) return body
  }
  return body
}

function displayDescription(text: string, title: string) {
  const body = String(text || '')
    .replace(/NEXT PRICE BREAK:\s*[\d,]+\s*=\s*\$[\d.]+/gi, '')
    .replace(/\s{2,}/g, ' ')
    .trim()
  return stripLeadingName(body, title)
}

/** A tile's title: the export's Name (already resolved into item_name), the
 * catalog's name, then the item number — so a tile is never titleless. */
function itemTitle(item: SurveyItem) {
  return (
    String(item.item_name || '').trim() ||
    String(item.netsuite_item_number || '').trim() ||
    `Item #${item.id}`
  )
}

function priceLabel(price: string) {
  const text = String(price || '').trim()
  if (!text) return ''
  return text.startsWith('$') ? text : `$${text}`
}

/** One item's picture: the catalog image, or a tidy neutral tile when there is none. */
function BookItemImage({ item }: { item: SurveyItem }) {
  const [failed, setFailed] = useState(false)
  const url = String(item.image_url || '').trim()
  const initials =
    item.item_name
      .split(/\s+/)
      .filter((word) => /[a-z0-9]/i.test(word))
      .slice(0, 2)
      .map((word) => word[0])
      .join('')
      .toUpperCase() || 'SB'
  useEffect(() => {
    setFailed(false)
  }, [url])
  if (!url || failed) {
    return (
      <div className="bb-item-image bb-item-image--empty" aria-label="No item picture">
        <span className="bb-item-initials">{initials}</span>
      </div>
    )
  }
  return (
    <div className="bb-item-image">
      <img src={url} alt="" loading="lazy" onError={() => setFailed(true)} />
    </div>
  )
}

/**
 * The public buy book, laid out as a document: the buy-in period at the top,
 * filters, then one row per item under its group headings. Page breaks are a
 * print setting — the screen is a continuous list, the printed sheet starts a
 * new page whenever the chosen facet changes.
 */
export function BuyBookReviewPage({
  companyName,
  companySlug,
  surveyItems,
  surveyLoading,
  surveyError,
  surveyQuery,
  selectedSurveyItemIds,
  setSurveyQuery,
  setSelectedSurveyItemIds,
  toggleSurveyItem,
  surveyPeriods,
  surveyPeriodId,
  surveyFilterResetToken,
  onSurveyPeriodChange,
  surveyMessage,
}: Props) {
  // The arrangement is the reader's, not the book's: it lives in this browser,
  // per storefront, and never touches the server. The search box is not part
  // of it. Read once, before the first paint, so the opening layout is the
  // remembered one and not a default flash.
  const prefsScope = companySlug || 'default'
  const [storedPrefs] = useState(() => readBuyBookPrefs(prefsScope))
  const [filters, setFilters] = useState<BookFilters>({ brand: '', channel: '', productType: '' })
  const [stack, setStack] = useState<BookFacetField[]>(storedPrefs ? storedPrefs.stack : DEFAULT_STACK)
  const [breakField, setBreakField] = useState<PageBreakField>(storedPrefs ? storedPrefs.breakField : '')
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const [dropIndex, setDropIndex] = useState<number | null>(null)
  const periodChecked = useRef(false)

  // The period is owned by the app (it drives the fetch), so the remembered one
  // is replayed once the period list is known and only when it still exists.
  useEffect(() => {
    if (periodChecked.current || surveyPeriods.length === 0) return
    periodChecked.current = true
    if (!storedPrefs?.periodId || storedPrefs.periodId === surveyPeriodId) return
    if (!surveyPeriods.some((period) => period.id === storedPrefs.periodId)) return
    onSurveyPeriodChange(storedPrefs.periodId)
  }, [surveyPeriods, surveyPeriodId, storedPrefs, onSurveyPeriodChange])

  // Save the arrangement as it changes. A period is only written once the
  // period list exists, so a first paint cannot clobber the remembered one.
  useEffect(() => {
    if (!periodChecked.current || !surveyPeriodId) return
    writeBuyBookPrefs(prefsScope, { stack, breakField, periodId: surveyPeriodId })
  }, [prefsScope, stack, breakField, surveyPeriodId, surveyPeriods])

  useEffect(() => {
    // A new period is a new book: the old period's filters would hide items
    // that do exist in it.
    setFilters({ brand: '', channel: '', productType: '' })
  }, [surveyFilterResetToken])

  const brandOptions = useMemo(() => facetOptions(surveyItems, filters, 'brand'), [surveyItems, filters])
  const channelOptions = useMemo(() => facetOptions(surveyItems, filters, 'channel'), [surveyItems, filters])
  const productTypeOptions = useMemo(
    () => facetOptions(surveyItems, filters, 'product_type'),
    [surveyItems, filters],
  )

  const filteredItems = useMemo(
    () =>
      surveyItems.filter((item) => {
        if (filters.brand && item.brand !== filters.brand) return false
        if (filters.channel && item.channel !== filters.channel) return false
        if (filters.productType && item.product_type !== filters.productType) return false
        return matchesSearch(item, surveyQuery)
      }),
    [surveyItems, filters, surveyQuery],
  )

  const rows = useMemo(
    () => buildBook(surveyItems, filteredItems, stack, breakField),
    [surveyItems, filteredItems, stack, breakField],
  )

  const visibleItems = filteredItems
  const allVisibleSelected =
    visibleItems.length > 0 && visibleItems.every((item) => selectedSurveyItemIds.includes(item.id))
  const selectedCount = selectedSurveyItemIds.length
  /** What the sheet will hold: the ticked items the filters still show. */
  const includedVisible = visibleItems.filter((item) => selectedSurveyItemIds.includes(item.id)).length

  function changeStack(next: BookFacetField[]) {
    setStack(next)
  }

  function setRowField(index: number, field: BookFacetField) {
    changeStack(stack.map((entry, position) => (position === index ? field : entry)))
  }

  function removeRow(index: number) {
    changeStack(stack.filter((_, position) => position !== index))
  }

  function addRow() {
    const unused = BOOK_FACET_FIELDS.find((option) => !stack.includes(option.field))
    if (unused) changeStack([...stack, unused.field])
  }

  function dropRow(from: number, to: number) {
    if (from === to) return
    const next = [...stack]
    const [moved] = next.splice(from, 1)
    next.splice(to, 0, moved)
    changeStack(next)
  }

  function resetSearch() {
    setSurveyQuery('')
    setFilters({ brand: '', channel: '', productType: '' })
  }

  function selectAllVisible() {
    const ids = new Set(selectedSurveyItemIds)
    visibleItems.forEach((item) => ids.add(item.id))
    setSelectedSurveyItemIds([...ids])
  }

  /** The items the Print button last asked for: what the sheet prints. */
  const [printItemIds, setPrintItemIds] = useState<number[] | null>(null)
  /** Each Print-button press, so the same selection prints again. */
  const [printRequest, setPrintRequest] = useState(0)

  /**
   * The printed book: the sheets the reader is printing, laid out by the same
   * stack and page-break field the screen uses. The Print button prints the
   * ticked items; Ctrl+P prints everything the filters show.
   */
  const printSheets = useMemo(() => {
    const source =
      printItemIds === null
        ? filteredItems
        : surveyItems.filter((item) => printItemIds.includes(item.id))
    return buildPrintPages(buildBook(surveyItems, source, stack, breakField), breakField)
  }, [printItemIds, surveyItems, filteredItems, stack, breakField])

  const printCount = printSheets.reduce((total, sheet) => total + sheet.rows.length, 0)

  useEffect(() => {
    // The sheet exists only for the length of one print; a stale copy would
    // print an old selection on the next Ctrl+P.
    const clear = () => setPrintItemIds(null)
    window.addEventListener('afterprint', clear)
    return () => window.removeEventListener('afterprint', clear)
  }, [])

  useEffect(() => {
    // Print after the sheet has been painted with the new item set. A timer,
    // not a frame callback: a background tab throttles animation frames, and
    // the click must not silently print nothing.
    if (printRequest === 0) return
    const timer = window.setTimeout(() => {
      window.print()
      // Backstop for a browser that never says afterprint: the sheet is one
      // print long, and a stale copy would print an old selection next time.
      window.setTimeout(() => setPrintItemIds(null), 500)
    }, 80)
    return () => window.clearTimeout(timer)
  }, [printRequest])

  function printSelection() {
    // The book on the sheet is the book on the page: ticked items the filters
    // still show, never items hidden behind a facet.
    const toPrint = visibleItems.filter((item) => selectedSurveyItemIds.includes(item.id))
    if (toPrint.length === 0) return
    setPrintItemIds(toPrint.map((item) => item.id))
    setPrintRequest((request) => request + 1)
  }

  const period = surveyPeriods.find((entry) => entry.id === surveyPeriodId)
  const periodWindow =
    period?.starts_on && period?.ends_on ? `${period.starts_on} to ${period.ends_on}` : ''
  const today = new Date().toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })

  const emptyMessage =
    surveyMessage ||
    (surveyPeriods.length === 0
      ? 'No buy-in periods are loaded for this storefront yet.'
      : 'No items match these filters.')

  return (
    <main className="bb-doc">
      <header className="bb-doc-head">
        <div className="bb-doc-titles">
          <p className="bb-doc-eyebrow">Buy Book</p>
          <h1>{companyName || 'Buy Book'}</h1>
          {period && (
            <p className="bb-doc-period">
              {period.name}
              {periodWindow ? ` · ${periodWindow}` : ''}
            </p>
          )}
          <p className="bb-doc-date">{today}</p>
        </div>
        <div className="bb-doc-actions">
          <span className="bb-doc-tally">
            {surveyLoading ? 'Loading…' : `${includedVisible} of ${visibleItems.length} items`}
          </span>
          <button type="button" onClick={selectAllVisible} disabled={visibleItems.length === 0}>
            {allVisibleSelected ? 'Select all' : 'Select all'}
          </button>
          <button type="button" onClick={() => setSelectedSurveyItemIds([])} disabled={selectedCount === 0}>
            Clear
          </button>
          <button
            className="bb-doc-print"
            type="button"
            aria-disabled={includedVisible === 0}
            disabled={includedVisible === 0}
            onClick={printSelection}
          >
            Print
          </button>
        </div>
      </header>

      <div className="bb-doc-filters">
        <select
          aria-label="Buy-in period"
          value={surveyPeriodId}
          disabled={surveyPeriods.length === 0}
          onChange={(event) => onSurveyPeriodChange(event.target.value)}
        >
          {surveyPeriods.length === 0 && <option value="">No buy-in periods</option>}
          {surveyPeriods.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {periodOptionLabel(entry)}
            </option>
          ))}
        </select>
        <select
          aria-label="Brand"
          value={filters.brand}
          onChange={(event) => setFilters({ ...filters, brand: event.target.value })}
        >
          <option value="">All brands</option>
          {brandOptions.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
        <select
          aria-label="Channel"
          value={filters.channel}
          onChange={(event) => setFilters({ ...filters, channel: event.target.value })}
        >
          <option value="">All channels</option>
          {channelOptions.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
        <select
          aria-label="Product type"
          value={filters.productType}
          onChange={(event) => setFilters({ ...filters, productType: event.target.value })}
        >
          <option value="">All product types</option>
          {productTypeOptions.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
        <input
          className="bb-doc-search"
          aria-label="Search items"
          value={surveyQuery}
          placeholder="Item, brand, channel, description…"
          onChange={(event) => setSurveyQuery(event.target.value)}
        />
        <button className="bb-doc-reset" type="button" onClick={resetSearch}>
          Reset
        </button>
      </div>

      <div className="bb-doc-tools">
        <div className="bb-doc-stack">
          <span className="bb-doc-tools-label">Group items by</span>
          <ol className="bb-doc-stack-rows">
            {stack.map((field, index) => (
              <li
                key={`${field}-${index}`}
                className={`bb-doc-stack-row${dropIndex === index && dragIndex !== null && dragIndex !== index ? ' is-drop' : ''}`}
                draggable
                onDragStart={(event) => {
                  setDragIndex(index)
                  event.dataTransfer.effectAllowed = 'move'
                  event.dataTransfer.setData('text/plain', String(index))
                }}
                onDragOver={(event) => {
                  event.preventDefault()
                  event.dataTransfer.dropEffect = 'move'
                  setDropIndex(index)
                }}
                onDragLeave={() => setDropIndex((current) => (current === index ? null : current))}
                onDrop={(event) => {
                  event.preventDefault()
                  const from = dragIndex ?? Number(event.dataTransfer.getData('text/plain'))
                  if (Number.isFinite(from)) dropRow(from, index)
                  setDragIndex(null)
                  setDropIndex(null)
                }}
                onDragEnd={() => {
                  setDragIndex(null)
                  setDropIndex(null)
                }}
              >
                <span className="bb-doc-stack-number">{index + 1}</span>
                <span className="bb-doc-stack-word">{index === 0 ? 'Group by' : 'then'}</span>
                <select
                  aria-label={`Grouping row ${index + 1}`}
                  value={field}
                  onChange={(event) => setRowField(index, event.target.value as BookFacetField)}
                >
                  {BOOK_FACET_FIELDS.map((option) => {
                    const usedElsewhere = stack.includes(option.field) && option.field !== field
                    return (
                      <option key={option.field} value={option.field} disabled={usedElsewhere}>
                        {option.label}
                      </option>
                    )
                  })}
                </select>
                <button
                  type="button"
                  className="bb-doc-remove"
                  aria-label={`Remove grouping row ${index + 1}`}
                  onClick={() => removeRow(index)}
                >
                  ×
                </button>
              </li>
            ))}
          </ol>
          <button
            type="button"
            className="bb-doc-add"
            onClick={addRow}
            disabled={stack.length >= BOOK_FACET_FIELDS.length}
          >
            + Add grouping
          </button>
        </div>
        <label className="bb-doc-breaks">
          <span className="bb-doc-tools-label">Page breaks</span>
          <select
            aria-label="Page breaks"
            value={breakField}
            onChange={(event) => setBreakField(event.target.value as PageBreakField)}
          >
            <option value="">No page breaks</option>
            {BOOK_FACET_FIELDS.map((option) => (
              <option key={option.field} value={option.field}>
                New page per {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {surveyError && <div className="bb-doc-error">{surveyError}</div>}

      <section className="bb-doc-list" aria-label="Buy book items">
        {rows.map((row) => {
          const item = row.item
          const selected = selectedSurveyItemIds.includes(item.id)
          const description = displayDescription(item.item_description, itemTitle(item))
          return (
            <Fragment key={item.id}>
              {row.headers.map((header) =>
                header.level === 0 ? (
                  <div className="bb-doc-group" key={`${item.id}-${header.field}`}>
                    <p className="bb-doc-eyebrow">{facetLabelOf(header.field)}</p>
                    <h2>{header.label}</h2>
                  </div>
                ) : (
                  <p className="bb-doc-subgroup" key={`${item.id}-${header.field}`}>
                    <span>{facetLabelOf(header.field)}</span>
                    {header.label}
                  </p>
                ),
              )}
              <article className={`bb-doc-item${selected ? '' : ' is-excluded'}`}>
                <label className="bb-doc-check">
                  <input
                    type="checkbox"
                    checked={selected}
                    onChange={() => toggleSurveyItem(item.id)}
                  />
                  <span>Include</span>
                </label>
                <BookItemImage item={item} />
                <div className="bb-doc-copy">
                  <h3 title={itemTitle(item)}>{itemTitle(item)}</h3>
                  <p className="bb-doc-meta">
                    {[item.brand, item.channel, item.product_type].filter(Boolean).join(' · ')}
                    {item.netsuite_item_number ? ` · ${item.netsuite_item_number}` : ''}
                  </p>
                  {description && <p className="bb-doc-desc">{description}</p>}
                </div>
                {priceLabel(item.price) && <div className="bb-doc-price">{priceLabel(item.price)}</div>}
              </article>
            </Fragment>
          )
        })}
        {!surveyLoading && rows.length === 0 && <p className="bb-doc-empty">{emptyMessage}</p>}
      </section>

      {/* Print only: the whole book, one sheet block per printed page. */}
      <div className="bb-print-book" aria-hidden="true">
        <section className="bb-print-cover">
          <h1>Buy Book</h1>
          <p>
            {period?.name ?? ''} · {printCount} item{printCount === 1 ? '' : 's'}
          </p>
        </section>
        {printSheets.map((sheet, pageIndex) => (
          <section
            className="bb-print-page"
            key={`print-${sheet.rows[0]?.item.id ?? pageIndex}-${pageIndex}`}
          >
            {sheet.rows.map((row) => (
              <Fragment key={`print-${row.item.id}`}>
                {row.headers.map((header) => (
                  <div className={`bb-print-head bb-print-head--${header.level}`} key={`${row.item.id}-${header.field}`}>
                    <span>{facetLabelOf(header.field)}</span>
                    {header.label}
                  </div>
                ))}
                <article className="bb-print-row">
                  <BookItemImage item={row.item} />
                  <div className="bb-print-copy">
                    <h4>{itemTitle(row.item)}</h4>
                    {row.item.netsuite_item_number && (
                      <p className="bb-print-num">{row.item.netsuite_item_number}</p>
                    )}
                    {priceLabel(row.item.price) && <p className="bb-print-price">{priceLabel(row.item.price)}</p>}
                    {displayDescription(row.item.item_description, itemTitle(row.item)) && (
                      <p className="bb-print-desc">
                        {displayDescription(row.item.item_description, itemTitle(row.item))}
                      </p>
                    )}
                  </div>
                </article>
              </Fragment>
            ))}
          </section>
        ))}
      </div>
    </main>
  )
}
