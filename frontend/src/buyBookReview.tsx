import { Fragment, useEffect, useMemo, useState } from 'react'
import type { BuyBookPeriod, SurveyItem } from './types'
import {
  BOOK_FACET_FIELDS,
  DEFAULT_GROUPING,
  buildBook,
  facetLabelOf,
  facetOptions,
  matchesSearch,
  paginate,
  printPages as buildPrintPages,
  type BookFacetField,
  type BookFilters,
  type BookHeader,
  type PageBreakField,
} from './buyBookGrouping'
import './buyBookReview.css'

type Props = {
  companyName?: string
  companyLogoUrl?: string
  companyBannerUrl?: string
  surveyItems: SurveyItem[]
  surveyLoading: boolean
  surveyError: string
  surveyQuery: string
  selectedSurveyItemIds: number[]
  setSurveyQuery: (value: string) => void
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

/** The sparkle from the SmartBuy mark, drawn small in the header. */
function Sparkle() {
  return (
    <svg className="bb-sparkle" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 1.5l1.9 6.1 6.1 1.9-6.1 1.9L12 17.5l-1.9-6.1L4 9.5l6.1-1.9L12 1.5z" />
      <path d="M19.5 15l.9 2.6 2.6.9-2.6.9-.9 2.6-.9-2.6-2.6-.9 2.6-.9.9-2.6z" opacity=".7" />
    </svg>
  )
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
      <img src={url} alt={item.item_name} loading="lazy" onError={() => setFailed(true)} />
    </div>
  )
}

function GroupHeadings({ headers }: { headers: BookHeader[] }) {
  if (headers.length === 0) return null
  return (
    <>
      {headers.map((header) =>
        header.level === 0 ? (
          <div className="bb-group bb-group--0" key={`${header.field}-${header.level}`}>
            <span className="bb-group-eyebrow">{facetLabelOf(header.field)}</span>
            <h2>{header.label}</h2>
          </div>
        ) : (
          <div className={`bb-group bb-group--${header.level}`} key={`${header.field}-${header.level}`}>
            <span className="bb-group-eyebrow">{facetLabelOf(header.field)}</span>
            <h3>{header.label}</h3>
          </div>
        ),
      )}
    </>
  )
}

export function BuyBookReviewPage({
  companyName,
  companyLogoUrl,
  surveyItems,
  surveyLoading,
  surveyError,
  surveyQuery,
  selectedSurveyItemIds,
  setSurveyQuery,
  toggleSurveyItem,
  surveyPeriods,
  surveyPeriodId,
  surveyFilterResetToken,
  onSurveyPeriodChange,
  surveyMessage,
}: Props) {
  const [filters, setFilters] = useState<BookFilters>({ brand: '', channel: '', productType: '' })
  const [stack, setStack] = useState<BookFacetField[]>(DEFAULT_STACK)
  const [breakField, setBreakField] = useState<PageBreakField>('')
  const [pageIndex, setPageIndex] = useState(0)
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const [dropIndex, setDropIndex] = useState<number | null>(null)

  useEffect(() => {
    // A new period is a new book: the old period's filters would hide items
    // that do exist in it.
    setFilters({ brand: '', channel: '', productType: '' })
    setPageIndex(0)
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
  const pages = useMemo(() => paginate(rows, breakField), [rows, breakField])
  const safePage = Math.min(pageIndex, Math.max(pages.length - 1, 0))
  const currentPageRows = pages[safePage] ?? []

  useEffect(() => {
    setPageIndex(0)
  }, [filters, surveyQuery, stack, breakField])

  const visibleItems = filteredItems
  const allVisibleSelected =
    visibleItems.length > 0 && visibleItems.every((item) => selectedSurveyItemIds.includes(item.id))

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

  function moveRow(index: number, direction: -1 | 1) {
    const target = index + direction
    if (target < 0 || target >= stack.length) return
    const next = [...stack]
    const [moved] = next.splice(index, 1)
    next.splice(target, 0, moved)
    changeStack(next)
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

  function toggleVisibleSelection() {
    visibleItems.forEach((item) => {
      const isSelected = selectedSurveyItemIds.includes(item.id)
      if (allVisibleSelected ? isSelected : !isSelected) toggleSurveyItem(item.id)
    })
  }

  /** The items the Print button last asked for: what the sheet prints. */
  const [printItemIds, setPrintItemIds] = useState<number[] | null>(null)
  /** Each Print-button press, so the same selection prints again. */
  const [printRequest, setPrintRequest] = useState(0)

  /**
   * The printed book: the page or pages the reader is printing, laid out by
   * the same `buildBook` + `paginate` the screen uses. The Print button narrows
   * it to the ticked items; Ctrl+P prints everything the filters show.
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
    if (selectedSurveyItemIds.length === 0) return
    setPrintItemIds([...selectedSurveyItemIds])
    setPrintRequest((request) => request + 1)
  }

  const selectedCount = selectedSurveyItemIds.length

  return (
    <main className="bb-page">
      <header className="bb-header">
        <div className="bb-header-inner">
          <img
            className="bb-logo"
            src={companyLogoUrl?.trim() || '/phillips-logo.png'}
            alt={companyName || 'Phillips'}
          />
          <div className="bb-header-mark">
            <span className="bb-crumb">Buy Book</span>
            <span className="bb-header-rule" aria-hidden="true" />
            <span className="bb-brand">
              <Sparkle />
              SmartBuy
            </span>
          </div>
        </div>
      </header>

      <section className="bb-card" aria-label="Buy book controls">
        <div className="bb-row bb-row--top">
          <div className="bb-field bb-field--period">
            <label className="bb-label" htmlFor="bb-period">
              Buy-in period
            </label>
            <div className="bb-select-wrap">
              <select
                id="bb-period"
                value={surveyPeriodId}
                disabled={surveyPeriods.length === 0}
                onChange={(event) => onSurveyPeriodChange(event.target.value)}
              >
                {surveyPeriods.length === 0 && <option value="">No buy-in periods</option>}
                {surveyPeriods.map((period) => (
                  <option key={period.id} value={period.id}>
                    {periodOptionLabel(period)}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="bb-field bb-field--search">
            <label className="bb-label" htmlFor="bb-search">
              Search
            </label>
            <input
              id="bb-search"
              className="bb-input"
              value={surveyQuery}
              placeholder="Item, brand, channel, description..."
              onChange={(event) => setSurveyQuery(event.target.value)}
            />
          </div>
        </div>

        <div className="bb-row bb-row--facets">
          <div className="bb-field">
            <label className="bb-label" htmlFor="bb-brand">
              Brand
            </label>
            <div className="bb-select-wrap">
              <select
                id="bb-brand"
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
            </div>
          </div>
          <div className="bb-field">
            <label className="bb-label" htmlFor="bb-channel">
              Channel
            </label>
            <div className="bb-select-wrap">
              <select
                id="bb-channel"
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
            </div>
          </div>
          <div className="bb-field">
            <label className="bb-label" htmlFor="bb-product-type">
              Product Type
            </label>
            <div className="bb-select-wrap">
              <select
                id="bb-product-type"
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
            </div>
          </div>

          <div className="bb-actions">
            <button className="bb-pill" type="button" onClick={resetSearch}>
              Reset Search
            </button>
            <button
              className="bb-pill"
              type="button"
              onClick={toggleVisibleSelection}
              disabled={visibleItems.length === 0}
            >
              {allVisibleSelected ? 'Clear Selection' : 'Select All'}
            </button>
            <button
              className="bb-pill bb-pill--print"
              type="button"
              aria-disabled={selectedCount === 0}
              onClick={printSelection}
            >
              Print Buy Book ({selectedCount})
            </button>
            <span className="bb-count">
              {surveyLoading ? 'Loading...' : `${visibleItems.length.toLocaleString()} items`}
            </span>
          </div>
        </div>

        <div className="bb-grouping">
          <p className="bb-section-label">Group items by</p>
          <ol className="bb-stack">
            {stack.map((field, index) => (
              <li
                key={`${field}-${index}`}
                className={`bb-stack-row${dropIndex === index && dragIndex !== null && dragIndex !== index ? ' is-drop' : ''}`}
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
                <span className="bb-stack-number">{index + 1}</span>
                <span className="bb-stack-word">{index === 0 ? 'Group by' : 'then'}</span>
                <div className="bb-select-wrap bb-select-wrap--stack">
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
                </div>
                <button
                  type="button"
                  className="bb-remove"
                  aria-label={`Remove grouping row ${index + 1}`}
                  onClick={() => removeRow(index)}
                >
                  ×
                </button>
                <div className="bb-stack-tools">
                  <button
                    type="button"
                    className="bb-move"
                    aria-label={`Move grouping row ${index + 1} up`}
                    disabled={index === 0}
                    onClick={() => moveRow(index, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="bb-move"
                    aria-label={`Move grouping row ${index + 1} down`}
                    disabled={index === stack.length - 1}
                    onClick={() => moveRow(index, 1)}
                  >
                    ↓
                  </button>
                </div>
              </li>
            ))}
          </ol>
          <button
            type="button"
            className="bb-add"
            onClick={addRow}
            disabled={stack.length >= BOOK_FACET_FIELDS.length}
          >
            <span aria-hidden="true">+</span> Add grouping
          </button>
        </div>

        <div className="bb-pagebreaks">
          <label className="bb-label" htmlFor="bb-breaks">
            Page breaks
          </label>
          <div className="bb-select-wrap bb-select-wrap--breaks">
            <select
              id="bb-breaks"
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
          </div>
        </div>
      </section>

      {surveyError && <div className="bb-error">{surveyError}</div>}

      <section className="bb-items" aria-label="Buy book items">
        {currentPageRows.map((row) => {
          const item = row.item
          return [
            row.headers.length > 0 ? <GroupHeadings key={`h-${item.id}`} headers={row.headers} /> : null,
            <article className="bb-item" key={item.id}>
              <label className="bb-check">
                <input
                  type="checkbox"
                  checked={selectedSurveyItemIds.includes(item.id)}
                  onChange={() => toggleSurveyItem(item.id)}
                />
                <span className="bb-check-box" aria-hidden="true" />
              </label>
              <BookItemImage item={item} />
              <div className="bb-item-copy">
                <h4 title={itemTitle(item)}>{itemTitle(item)}</h4>
                {item.netsuite_item_number && (
                  <p className="bb-item-number" title="NetSuite item number">
                    {item.netsuite_item_number}
                  </p>
                )}
                {item.item_description && (
                  <p className="bb-item-desc">
                    {displayDescription(item.item_description, itemTitle(item))}
                  </p>
                )}
                <div className="bb-item-foot">
                  {priceLabel(item.price) && <span className="bb-item-price">{priceLabel(item.price)}</span>}
                  <span className="bb-item-meta">
                    {[item.channel, item.product_type].filter(Boolean).join(' · ')}
                  </span>
                </div>
              </div>
            </article>,
          ]
        })}
        {!surveyLoading && currentPageRows.length === 0 && (
          <div className="bb-empty">
            {surveyMessage ||
              (surveyPeriods.length === 0
                ? 'No buy-in periods are loaded for this storefront yet.'
                : 'No items match these filters.')}
          </div>
        )}
      </section>

      {/* Print only: the whole book, one section per screen page, so a browser
          print (and the Print button's own document) break in the same places. */}
      <div className="bb-print-book" aria-hidden="true">
        <section className="bb-print-cover">
          <h1>Buy Book</h1>
          <p>
            {surveyPeriods.find((entry) => entry.id === surveyPeriodId)?.name ?? ''} · {printCount}{' '}
            item{printCount === 1 ? '' : 's'}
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

      <div className="bb-pager bb-pager--after-list">
        <button
          className="bb-pill"
          type="button"
          disabled={safePage <= 0}
          onClick={() => setPageIndex(Math.max(safePage - 1, 0))}
        >
          Back
        </button>
        <span className="bb-page-count">
          Page {pages.length === 0 ? 0 : safePage + 1} of {pages.length}
        </span>
        <button
          className="bb-pill"
          type="button"
          disabled={pages.length === 0 || safePage >= pages.length - 1}
          onClick={() => setPageIndex(Math.min(safePage + 1, pages.length - 1))}
        >
          Next
        </button>
      </div>

      <footer className="bb-footer">
        <p>
          Buy Book setup — Group items by + Page breaks (new). Phillips storefront, SmartBuy front end.
        </p>
        <p>
          Review build: the 2026-Phillips Buy H127 (9/28-10/4) period with its 63 items; pictures are
          the Phillips catalog&apos;s item images, and an item without one shows a neutral placeholder.
        </p>
      </footer>
    </main>
  )
}
