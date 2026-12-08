import { BOOK_FACET_FIELDS, type BookFacetField, type PageBreakField } from './buyBookGrouping'

/**
 * The arrangement a reader keeps in their own browser: the grouping stack, the
 * page-break field and the buy-in period they were last on.
 *
 * This is a browser preference, not book data: it is written only by the page
 * (never sent to the server), it is per storefront, and a different browser or
 * a cleared storage starts from the defaults. The search text is deliberately
 * not kept — it is a momentary narrowing, not part of the arrangement.
 */
export type BuyBookPrefs = {
  stack: BookFacetField[]
  breakField: PageBreakField
  periodId: string
}

const STORAGE_VERSION = 'v1'
const FIELDS = new Set<string>(BOOK_FACET_FIELDS.map((option) => option.field))

function storageKey(scope: string) {
  return `smartbuy.buyBook.${STORAGE_VERSION}.${scope || 'default'}`
}

function isField(value: unknown): value is BookFacetField {
  return typeof value === 'string' && FIELDS.has(value)
}

export function readBuyBookPrefs(scope: string): BuyBookPrefs | null {
  try {
    const raw = window.localStorage.getItem(storageKey(scope))
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<BuyBookPrefs>
    const stack: BookFacetField[] = []
    if (Array.isArray(parsed.stack)) {
      for (const field of parsed.stack) {
        // A value this build does not know (an older or newer deck) is
        // dropped rather than widening the grouping to something unnamed.
        if (isField(field) && !stack.includes(field)) stack.push(field)
      }
    }
    return {
      stack,
      breakField: isField(parsed.breakField) ? parsed.breakField : '',
      periodId: typeof parsed.periodId === 'string' ? parsed.periodId : '',
    }
  } catch {
    return null
  }
}

export function writeBuyBookPrefs(scope: string, prefs: BuyBookPrefs): void {
  try {
    window.localStorage.setItem(storageKey(scope), JSON.stringify(prefs))
  } catch {
    // Private-mode storage can refuse the write; the book still works, it just
    // forgets the arrangement.
  }
}
