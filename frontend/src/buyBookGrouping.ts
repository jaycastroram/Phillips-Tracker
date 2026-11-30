import type { SurveyItem } from './types'

/** The facets a grouping row can name. */
export type BookFacetField = 'brand' | 'channel' | 'product_type' | 'key_program'

/** One row of the ordered grouping stack. Array order is display order. */
export type GroupingRow = { field: BookFacetField }

/** The separate page-break control under the stack; '' is "No page breaks". */
export type PageBreakField = '' | BookFacetField

export const BOOK_FACET_FIELDS: { field: BookFacetField; label: string }[] = [
  { field: 'brand', label: 'Brand' },
  { field: 'channel', label: 'Channel' },
  { field: 'product_type', label: 'Product Type' },
  { field: 'key_program', label: 'Key Program' },
]

export const DEFAULT_GROUPING: GroupingRow[] = [
  { field: 'brand' },
  { field: 'channel' },
  { field: 'product_type' },
]

export type BookFilters = {
  brand: string
  channel: string
  productType: string
}

export type BookHeader = {
  field: BookFacetField
  label: string
  level: number
}

export type BookRow = {
  item: SurveyItem
  /** Every level this item sits in, carried from the last value change. */
  path: BookHeader[]
  /** Only the levels that changed at this item: what a header draws. */
  headers: BookHeader[]
  /** The page-break facet's value, used to split pages. */
  breakValue: string
}

export function facetLabelOf(field: BookFacetField) {
  return BOOK_FACET_FIELDS.find((option) => option.field === field)?.label ?? field
}

export function facetValue(item: SurveyItem, field: BookFacetField) {
  return String(item[field] ?? '').trim()
}

/** Case and spacing folded, the way the server folds a group key. */
function facetKey(value: string) {
  return value.toLowerCase().replace(/\s+/g, ' ')
}

const EMPTY_LABEL: Record<BookFacetField, string> = {
  brand: 'No brand',
  channel: 'No channel',
  product_type: 'No product type',
  key_program: 'No program',
}

function headerFor(field: BookFacetField, item: SurveyItem, level: number): BookHeader {
  const raw = facetValue(item, field)
  return { field, label: raw || EMPTY_LABEL[field], level }
}

export function matchesSearch(item: SurveyItem, query: string) {
  const needle = query.trim().toLowerCase()
  if (!needle) return true
  const haystack = [
    item.item_name,
    item.brand,
    item.channel,
    item.product_type,
    item.key_program,
    item.item_description,
    item.price,
  ]
    .join(' ')
    .toLowerCase()
  return needle
    .split(/\s+/)
    .filter(Boolean)
    .every((word) => haystack.includes(word))
}

/** The brand / channel / type drop-downs: the period's values, narrowed by the other filters. */
export function facetOptions(
  periodItems: SurveyItem[],
  filters: BookFilters,
  field: 'brand' | 'channel' | 'product_type',
) {
  const values = new Map<string, string>()
  for (const item of periodItems) {
    const passBrand = field === 'brand' || !filters.brand || item.brand === filters.brand
    const passChannel = field === 'channel' || !filters.channel || item.channel === filters.channel
    const passType =
      field === 'product_type' || !filters.productType || item.product_type === filters.productType
    if (!passBrand || !passChannel || !passType) continue
    const display = String(item[field] ?? '').trim()
    if (!display) continue
    const key = facetKey(display)
    if (!values.has(key)) values.set(key, display)
  }
  const selected = field === 'brand' ? filters.brand : field === 'channel' ? filters.channel : filters.productType
  const options = [...values.values()].sort((first, second) => first.localeCompare(second))
  if (selected && !options.includes(selected)) options.push(selected)
  return options
}

/** Rank a facet's values by where they first appear in the period's own order. */
function rankValues(periodItems: SurveyItem[], field: BookFacetField) {
  const ranks = new Map<string, number>()
  const labels = new Map<string, string>()
  for (const item of periodItems) {
    const raw = facetValue(item, field)
    const key = facetKey(raw)
    if (!key || ranks.has(key)) continue
    ranks.set(key, ranks.size)
    labels.set(key, raw)
  }
  return { ranks, labels }
}

/**
 * The item's own place in the catalog: the Buy In's Multi-Order Sort, which
 * the item table keeps in ``sort_order``. 0 means the item has none.
 */
function multiOrderSort(item: SurveyItem) {
  const value = Number(item.sort_order)
  return Number.isFinite(value) && value > 0 ? value : 0
}

/** The name the book prints, folded for comparison so case never reorders it. */
function sortName(item: SurveyItem) {
  return (String(item.item_name || '').trim() || String(item.netsuite_item_number || '').trim() || `#${item.id}`)
    .toLowerCase()
}

/**
 * The order inside the innermost group. Items with a Multi-Order Sort come
 * first, in that order; the rest follow by name. The catalog's own sequence is
 * never the last word - it shifts with any change to the period, so two items
 * with the same facets and the same (or no) sort would swap places.
 */
function compareItems(first: SurveyItem, second: SurveyItem) {
  const firstSort = multiOrderSort(first)
  const secondSort = multiOrderSort(second)
  if (firstSort !== secondSort) {
    if (firstSort === 0) return 1
    if (secondSort === 0) return -1
    return firstSort - secondSort
  }
  const byName = sortName(first).localeCompare(sortName(second), undefined, { numeric: true })
  if (byName !== 0) return byName
  // Same facets, same sort, same name: only then may the row's own id decide,
  // which is stable and says nothing about catalog order.
  return first.id - second.id
}

/**
 * Order the period's items by the stack, and derive the headings and page
 * breaks the book draws.
 *
 * The stack decides display order only: the first row sorts first, the next
 * sorts inside it. Values keep the period's original sequence (the buy-in's
 * own order), never alphabetical. Page breaks are their own control: a page
 * starts whenever the chosen facet's value changes, whether or not the stack
 * also groups by it.
 */
export function buildBook(
  periodItems: SurveyItem[],
  filteredItems: SurveyItem[],
  stack: BookFacetField[],
  breakField: PageBreakField,
): BookRow[] {
  const ranks = new Map<BookFacetField, ReturnType<typeof rankValues>>()
  for (const field of stack) {
    if (!ranks.has(field)) ranks.set(field, rankValues(periodItems, field))
  }
  if (breakField && !ranks.has(breakField)) {
    ranks.set(breakField, rankValues(periodItems, breakField))
  }

  const ordered = filteredItems
    .map((item) => ({ item }))
    .sort((first, second) => {
      for (const field of stack) {
        const table = ranks.get(field)!
        const firstKey = facetKey(facetValue(first.item, field))
        const secondKey = facetKey(facetValue(second.item, field))
        // A blank value sorts last inside its parent.
        const firstRank = firstKey ? (table.ranks.get(firstKey) ?? table.ranks.size) : Number.MAX_SAFE_INTEGER
        const secondRank = secondKey ? (table.ranks.get(secondKey) ?? table.ranks.size) : Number.MAX_SAFE_INTEGER
        if (firstRank !== secondRank) return firstRank - secondRank
      }
      return compareItems(first.item, second.item)
    })

  const rows: BookRow[] = []
  let previousKeys: string[] | null = null
  let previousPath: BookHeader[] = []
  for (const { item } of ordered) {
    const keys = stack.map((field) => facetKey(facetValue(item, field)))
    const headers: BookHeader[] = []
    if (previousKeys === null) {
      headers.push(...stack.map((field, level) => headerFor(field, item, level)))
    } else {
      for (let level = 0; level < stack.length; level += 1) {
        if (keys[level] !== previousKeys[level]) {
          for (let changed = level; changed < stack.length; changed += 1) {
            headers.push(headerFor(stack[changed], item, changed))
          }
          break
        }
      }
    }
    const byLevel = new Map<number, BookHeader>()
    for (const header of previousPath) byLevel.set(header.level, header)
    for (const header of headers) byLevel.set(header.level, header)
    const path = [...byLevel.values()].sort((first, second) => first.level - second.level)
    rows.push({
      item,
      path,
      headers,
      breakValue: breakField ? facetKey(facetValue(item, breakField)) : '',
    })
    previousKeys = keys
    previousPath = path
  }
  return rows
}

/**
 * Split the book into pages at the page-break facet's value changes; with no
 * page break chosen the whole book is one page. A page that opens on a deeper
 * group names its whole path, so a reader landing on page 3 sees the brand too.
 */
export function paginate(rows: BookRow[], breakField: PageBreakField): BookRow[][] {
  if (rows.length === 0) return []
  const pages: BookRow[][] = []
  let current: BookRow[] = []
  let previousBreak: string | null = null
  for (const row of rows) {
    const startsPage = current.length > 0 && breakField !== '' && row.breakValue !== previousBreak
    if (startsPage) {
      pages.push(current)
      current = []
    }
    if (current.length === 0) {
      current.push({ ...row, headers: row.path })
    } else {
      current.push(row)
    }
    previousBreak = row.breakValue
  }
  if (current.length > 0) pages.push(current)
  return pages
}
