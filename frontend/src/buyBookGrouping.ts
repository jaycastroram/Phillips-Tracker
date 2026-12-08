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

/** The book opens grouped by Brand alone; the reader may add more rows. */
export const DEFAULT_GROUPING: GroupingRow[] = [{ field: 'brand' }]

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

/* ---------------------------------------------------------------------------
   The order inside a group.

   The catalog record's ``sort_order`` is one account-wide number per item and
   interleaves brands, so it is never read here. A buy-in line's
   ``multi_order_sort`` (carried from the period's item export) wins; an item
   without one sorts by its printed name. This is the browser half of
   ``backend/buy_book_sort.py`` and must stay identical to it.
   --------------------------------------------------------------------------- */

const SIZE_RANK: Record<string, number> = {
  xs: 0, s: 1, m: 2, l: 3, xl: 4, '2xl': 5, '3xl': 6, '4xl': 7, '5xl': 8, '6xl': 9,
}

type NaturalPart = [0, number] | [1, string]

/** Case, spacing and punctuation folded away, the way the name is compared. */
export function foldName(value: string): string {
  return String(value || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
}

/** Digit runs compare as numbers, words as text; a number sorts before a word. */
function naturalKey(text: string): NaturalPart[] {
  const parts: NaturalPart[] = []
  for (const chunk of text.match(/\d+|\D+/g) ?? []) {
    parts.push(/^\d+$/.test(chunk) ? [0, Number(chunk)] : [1, chunk])
  }
  return parts
}

function compareNatural(first: NaturalPart[], second: NaturalPart[]): number {
  const length = Math.min(first.length, second.length)
  for (let index = 0; index < length; index += 1) {
    const [firstKind, firstValue] = first[index]
    const [secondKind, secondValue] = second[index]
    if (firstKind !== secondKind) return firstKind - secondKind
    if (firstKind === 0) {
      const diff = (firstValue as number) - (secondValue as number)
      if (diff !== 0) return diff
    } else if (firstValue !== secondValue) {
      return (firstValue as string) < (secondValue as string) ? -1 : 1
    }
  }
  return first.length - second.length
}

/** The name without a trailing size token, and that token's ladder rank. */
function splitSize(folded: string): { base: string; size: number } {
  const tokens = folded.split(' ').filter(Boolean)
  const last = tokens[tokens.length - 1]
  if (last && Object.prototype.hasOwnProperty.call(SIZE_RANK, last)) {
    return { base: tokens.slice(0, -1).join(' '), size: SIZE_RANK[last] }
  }
  return { base: folded, size: 0 }
}

function multiOrderNumber(value: unknown): number {
  const number = Number(String(value ?? '').trim())
  return Number.isFinite(number) && number > 0 ? Math.trunc(number) : 0
}

/** The title the book prints: the item name, else the NetSuite item number. */
function printedName(item: SurveyItem): string {
  return String(item.item_name || '').trim() || String(item.netsuite_item_number || '').trim()
}

/**
 * The total order inside a group: a Multi-Order Sort first (ascending), then
 * everything without one by natural, size-aware name, then the item number and
 * the row id.
 */
export function compareBookItems(first: SurveyItem, second: SurveyItem): number {
  const firstOrder = multiOrderNumber(first.multi_order_sort)
  const secondOrder = multiOrderNumber(second.multi_order_sort)
  if (firstOrder !== secondOrder) {
    if (firstOrder === 0) return 1
    if (secondOrder === 0) return -1
    return firstOrder - secondOrder
  }
  const firstName = foldName(printedName(first))
  const secondName = foldName(printedName(second))
  if (!firstName !== !secondName) return firstName ? -1 : 1
  if (firstName && secondName) {
    const firstSize = splitSize(firstName)
    const secondSize = splitSize(secondName)
    const byName = compareNatural(naturalKey(firstSize.base), naturalKey(secondSize.base))
    if (byName !== 0) return byName
    if (firstSize.size !== secondSize.size) return firstSize.size - secondSize.size
  }
  const byNumber = compareNatural(naturalKey(foldName(String(first.netsuite_item_number || ''))),
    naturalKey(foldName(String(second.netsuite_item_number || ''))))
  if (byNumber !== 0) return byNumber
  return first.id - second.id
}

/**
 * Order the period's items by the stack, and derive the headings and page
 * breaks the book draws.
 *
 * The within-group order is ``compareBookItems``; the facet ranking is taken
 * from that same order, so a brand block opens where its first item sits in
 * the book's sequence rather than where the account-wide catalog put it. The
 * stack decides display order only: the first row sorts first, the next sorts
 * inside it. Page breaks are their own control: a page starts whenever the
 * chosen facet's value changes, whether or not the stack also groups by it.
 */
export function buildBook(
  periodItems: SurveyItem[],
  filteredItems: SurveyItem[],
  stack: BookFacetField[],
  breakField: PageBreakField,
): BookRow[] {
  const bookOrder = [...periodItems].sort(compareBookItems)
  const ranks = new Map<BookFacetField, ReturnType<typeof rankValues>>()
  for (const field of stack) {
    if (!ranks.has(field)) ranks.set(field, rankValues(bookOrder, field))
  }
  if (breakField && !ranks.has(breakField)) {
    ranks.set(breakField, rankValues(bookOrder, breakField))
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
      return compareBookItems(first.item, second.item)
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
