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

/* ---------------------------------------------------------------------------
   The print sheet's geometry.

   The sheet is landscape Letter inside 10mm margins, so the content box is
   259 x 196 mm - 979 x 740.8 px at 96 dpi. That is much shorter than the
   portrait sheet the tiles were tuned for, and a brand page also carries a
   heading line for every brand/channel/type change, so a brand with many
   sub-groups cannot keep its tiles at the portrait height and still fit one
   sheet. `printPages` therefore lays the tiles out against the sheet itself:
   a page ends where the next line would overrun it, and the rest of a group
   continues on a fresh sheet under a repeated heading.

   These numbers are the print CSS's own numbers - six columns, 142px tile
   rows, 22/15/14px heading rows, a 5px gap - so the packing matches the grid
   the browser paints. A mismatch shows up as a tile sliced by the page edge,
   which is checked by printing.
   --------------------------------------------------------------------------- */
export const PRINT_COLUMNS = 6
const PRINT_TILE_ROW = 142
const PRINT_HEAD_ROW: Record<number, number> = { 0: 22, 1: 15, 2: 14 }
const PRINT_ROW_GAP = 5
const PRINT_SHEET_HEIGHT = 736

/** One printed sheet: the rows it holds, and whether it continues a group. */
export type PrintPage = { rows: BookRow[]; continued: boolean }

type PrintLine = { height: number; rowIndexes: number[] }

/** Lay one group out as grid lines: a heading takes a line of its own. */
function printLines(group: BookRow[]): PrintLine[] {
  const lines: PrintLine[] = []
  let tiles: PrintLine | null = null
  const closeTiles = () => {
    if (tiles) {
      lines.push(tiles)
      tiles = null
    }
  }
  group.forEach((row, index) => {
    if (row.headers.length > 0) {
      closeTiles()
      row.headers.forEach((header) => {
        lines.push({ height: PRINT_HEAD_ROW[header.level] ?? PRINT_HEAD_ROW[2], rowIndexes: [] })
      })
    }
    if (!tiles || tiles.rowIndexes.length === PRINT_COLUMNS) {
      closeTiles()
      tiles = { height: PRINT_TILE_ROW, rowIndexes: [] }
    }
    tiles.rowIndexes.push(index)
  })
  closeTiles()
  return lines
}

function lineBlockHeight(lines: PrintLine[]) {
  const painted = lines.reduce((total, line) => total + line.height, 0)
  return painted + Math.max(lines.length - 1, 0) * PRINT_ROW_GAP
}

/** Split a group's lines into sheets, never leaving a heading at a sheet foot. */
function printSheets(group: BookRow[]): BookRow[][] {
  const lines = printLines(group)
  const sheets: PrintLine[][] = []
  let sheet: PrintLine[] = []
  for (const line of lines) {
    if (sheet.length > 0 && lineBlockHeight([...sheet, line]) > PRINT_SHEET_HEIGHT) {
      const carry: PrintLine[] = []
      while (sheet.length > 0 && sheet[sheet.length - 1].rowIndexes.length === 0) {
        carry.unshift(sheet.pop() as PrintLine)
      }
      sheets.push(sheet)
      sheet = carry
    }
    sheet.push(line)
  }
  if (sheet.length > 0) sheets.push(sheet)
  return sheets.map((sheetLines) => {
    const first = sheetLines.find((line) => line.rowIndexes.length > 0)
    const last = [...sheetLines].reverse().find((line) => line.rowIndexes.length > 0)
    if (!first || !last) return group
    return group.slice(first.rowIndexes[0], (last.rowIndexes.at(-1) as number) + 1)
  })
}

/**
 * The pages a printed book is made of: the group breaks the reader chose, and
 * a group too tall for one sheet continued on the next under its own heading.
 */
export function printPages(rows: BookRow[], breakField: PageBreakField): PrintPage[] {
  const pages: PrintPage[] = []
  for (const group of paginate(rows, breakField)) {
    printSheets(group).forEach((sheetRows, index) => {
      const head = sheetRows[0]
      const path = head.path.map((header) =>
        index > 0 && header.level === 0 ? { ...header, label: `${header.label} (continued)` } : header,
      )
      const rest = sheetRows.slice(1)
      pages.push({
        rows: [{ ...head, headers: path }, ...rest],
        continued: index > 0,
      })
    })
  }
  return pages
}
