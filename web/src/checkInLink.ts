// Tapping a check-in notification (Milestone 11e, web/DESIGN.md "Notifications"): the notification opens
// /?check-in=<session id>&week=<its Monday>, and the app opens that session's check-in on Week.

import type { Block } from './api'
import type { DateString } from './time'

/** A notification's link: which session, and the week it's in. */
export interface CheckInLink {
  blockId: string
  week: DateString
}

const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const DATE = /^\d{4}-\d{2}-\d{2}$/
const REMEMBERED = 'mycal.checkInLink'

/** The link in an address's query (`?check-in=...&week=...`), or null if it has none or it's malformed. */
export function readCheckInLink(search: string): CheckInLink | null {
  const params = new URLSearchParams(search)
  const blockId = params.get('check-in')
  const week = params.get('week')
  if (!blockId || !ID.test(blockId) || !week || !DATE.test(week)) return null
  return { blockId: blockId.toLowerCase(), week }
}

type KeyValue = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

function session(): KeyValue | null {
  try {
    return window.sessionStorage
  } catch {
    return null
  }
}

/** Keep the link across signing in: Google brings the browser back to the bare page address. */
export function rememberCheckInLink(link: CheckInLink, kv: KeyValue | null = session()): void {
  kv?.setItem(REMEMBERED, JSON.stringify(link))
}

/** The link kept before signing in, if any, forgotten as it's read. */
export function takeRememberedCheckInLink(kv: KeyValue | null = session()): CheckInLink | null {
  const saved = kv?.getItem(REMEMBERED)
  kv?.removeItem(REMEMBERED)
  if (!saved) return null
  try {
    const { blockId, week } = JSON.parse(saved) as CheckInLink
    return readCheckInLink(`?check-in=${blockId}&week=${week}`)
  } catch {
    return null
  }
}

// Where public/sw.js keeps a tapped notification's link (its TAPPED_CACHE and TAPPED_KEY).
const TAPPED_CACHE = 'mycal-tapped'
const TAPPED_KEY = '/tapped-link'
/** A tapped link older than this is dropped, so one left behind never opens a check-in much later. */
export const TAPPED_FOR_MS = 15 * 60 * 1000

/** The part of Cache Storage takeTappedCheckInLink uses, so tests can pass a stand-in. */
export interface TappedStore {
  open(name: string): Promise<{ match(key: string): Promise<Response | undefined>; delete(key: string): Promise<boolean> }>
}

function cacheStorage(): TappedStore | null {
  try {
    return typeof caches === 'undefined' ? null : caches
  } catch {
    return null
  }
}

/**
 * The link of the notification tapped last, kept by the service worker, if it's fresh; forgotten as it's
 * read. The page asks at startup and each time it comes to the front, since on iOS the address the worker
 * opens and its message can both be lost.
 */
export async function takeTappedCheckInLink(
  now: number = Date.now(),
  store: TappedStore | null = cacheStorage(),
): Promise<CheckInLink | null> {
  if (!store) return null
  try {
    const cache = await store.open(TAPPED_CACHE)
    const response = await cache.match(TAPPED_KEY)
    if (!response) return null
    await cache.delete(TAPPED_KEY)
    const { url, at } = (await response.json()) as { url?: unknown; at?: unknown }
    if (typeof url !== 'string' || typeof at !== 'number' || now - at > TAPPED_FOR_MS || at > now + 60_000) return null
    return readCheckInLink(new URL(url, 'https://mycal.invalid').search)
  } catch {
    return null
  }
}

/** What opening the link does, given the week it points into. */
export type LinkOutcome = { kind: 'open'; block: Block } | { kind: 'answered' } | { kind: 'gone' }

/**
 * The check-in opens unless you answered it yourself (done, partly or not done). A session the 4-hour rule
 * counted as unanswered still opens, so it can be answered late, as Today's dashed circle allows.
 */
export function linkOutcome(blocks: Block[], blockId: string): LinkOutcome {
  const block = blocks.find((b) => b.id === blockId)
  if (!block) return { kind: 'gone' }
  if (block.status === 'done' || block.status === 'partial' || block.status === 'missed') return { kind: 'answered' }
  return { kind: 'open', block }
}

/** The event push.ts sends when a notification is tapped while the app is already open. */
export const CHECK_IN_LINK_EVENT = 'mycal:check-in-link'
