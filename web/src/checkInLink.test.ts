import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import type { Block } from './api'
import {
  linkOutcome,
  readCheckInLink,
  rememberCheckInLink,
  TAPPED_FOR_MS,
  takeRememberedCheckInLink,
  takeTappedCheckInLink,
} from './checkInLink'

const ID = '3b5acd7c-eaf4-4a78-8696-00ba8ae842e7'

describe('readCheckInLink', () => {
  it("reads the job's link", () => {
    expect(readCheckInLink(`?check-in=${ID}&week=2026-11-16`)).toEqual({ blockId: ID, week: '2026-11-16' })
  })

  it('ignores a missing or malformed link', () => {
    expect(readCheckInLink('?week=2026-11-16')).toBeNull()
    expect(readCheckInLink(`?check-in=${ID}`)).toBeNull()
    expect(readCheckInLink('?check-in=not-an-id&week=2026-11-16')).toBeNull()
    expect(readCheckInLink(`?check-in=${ID}&week=Monday`)).toBeNull()
  })
})

describe('remembering across sign-in', () => {
  function memory() {
    const data = new Map<string, string>()
    return {
      data,
      getItem: (key: string) => data.get(key) ?? null,
      setItem: (key: string, value: string) => void data.set(key, value),
      removeItem: (key: string) => void data.delete(key),
    }
  }

  it('gives the link back once', () => {
    const kv = memory()
    rememberCheckInLink({ blockId: ID, week: '2026-11-16' }, kv)
    expect(takeRememberedCheckInLink(kv)).toEqual({ blockId: ID, week: '2026-11-16' })
    expect(takeRememberedCheckInLink(kv)).toBeNull()
  })

  it('drops something unreadable', () => {
    const kv = memory()
    kv.setItem('mycal.checkInLink', '{nope')
    expect(takeRememberedCheckInLink(kv)).toBeNull()
  })
})

describe('linkOutcome', () => {
  const block = (status: Block['status']) => ({ id: ID, status }) as Block

  it('opens a session waiting for an answer, or one the 4-hour rule counted as unanswered', () => {
    expect(linkOutcome([block('planned')], ID).kind).toBe('open')
    expect(linkOutcome([block('unanswered')], ID).kind).toBe('open')
  })

  it('says a session answered by hand is already checked in', () => {
    for (const status of ['done', 'partial', 'missed'] as const) expect(linkOutcome([block(status)], ID).kind).toBe('answered')
  })

  it('says when the session is gone', () => {
    expect(linkOutcome([], ID).kind).toBe('gone')
  })
})

describe('the service worker', () => {
  /** Run web/public/sw.js with a stand-in `self`, and return what it showed for one push. */
  async function show(payload: unknown) {
    const listeners = new Map<string, (event: unknown) => void>()
    const showNotification = vi.fn(async () => undefined)
    const self = {
      addEventListener: (type: string, listener: (event: unknown) => void) => listeners.set(type, listener),
      registration: { showNotification },
      location: { origin: 'https://mycal.example' },
    }
    new Function('self', readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8'))(self)
    let waited: Promise<unknown> = Promise.resolve()
    listeners.get('push')?.({ data: { json: () => payload, text: () => '' }, waitUntil: (p: Promise<unknown>) => (waited = p) })
    await waited
    return showNotification.mock.calls[0] as unknown as [string, { tag?: string; data: { url: string } }]
  }

  it("shows a check-in with its session's tag and link", async () => {
    const url = `/?check-in=${ID}&week=2026-11-16`
    const [title, options] = await show({ title: 'Check in: Lecture', body: 'Ended 9:55am.', url, tag: `check-in-${ID}` })
    expect(title).toBe('Check in: Lecture')
    expect(options.tag).toBe(`check-in-${ID}`)
    expect(options.data.url).toBe(url)
  })

  it('shows a push without a tag as before', async () => {
    const [, options] = await show({ title: 'MyCal test', body: 'Sent' })
    expect(options.tag).toBeUndefined()
    expect(options.data.url).toBe('/')
  })

  /** Tap a notification in web/public/sw.js with a stand-in `self`; returns its cache and what it did. */
  async function tap(url: string, windows: { url: string }[]) {
    const listeners = new Map<string, (event: unknown) => void>()
    const store = memoryCaches()
    const posted = vi.fn()
    const opened = vi.fn(async () => undefined)
    const self = {
      addEventListener: (type: string, listener: (event: unknown) => void) => listeners.set(type, listener),
      location: { origin: 'https://mycal.example' },
      caches: store,
      clients: {
        matchAll: async () => windows.map((w) => ({ ...w, postMessage: posted, focus: async () => undefined })),
        openWindow: opened,
      },
    }
    new Function('self', readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8'))(self)
    let waited: Promise<unknown> = Promise.resolve()
    listeners.get('notificationclick')?.({
      notification: { close: () => undefined, data: { url } },
      waitUntil: (p: Promise<unknown>) => (waited = p),
    })
    await waited
    return { store, posted, opened }
  }

  it('keeps a tapped link for the page, and still opens or messages the app', async () => {
    const url = `/?check-in=${ID}&week=2026-11-16`
    const closed = await tap(url, [])
    expect(closed.opened).toHaveBeenCalledWith(`https://mycal.example${url}`)
    expect(await takeTappedCheckInLink(Date.now(), closed.store)).toEqual({ blockId: ID, week: '2026-11-16' })

    const running = await tap(url, [{ url: 'https://mycal.example/?view=today' }])
    expect(running.posted).toHaveBeenCalledWith({ type: 'open', url: `https://mycal.example${url}` })
    expect(await takeTappedCheckInLink(Date.now(), running.store)).toEqual({ blockId: ID, week: '2026-11-16' })
  })
})

/** A stand-in for Cache Storage, holding Responses the way the real one does. */
function memoryCaches() {
  const caches = new Map<string, Map<string, Response>>()
  return {
    caches,
    async open(name: string) {
      const cache = caches.get(name) ?? new Map<string, Response>()
      caches.set(name, cache)
      return {
        put: async (key: string, response: Response) => void cache.set(key, response),
        match: async (key: string) => cache.get(key)?.clone(),
        delete: async (key: string) => cache.delete(key),
      }
    },
  }
}

describe('a tapped link kept by the service worker', () => {
  async function kept(url: string, at: number) {
    const store = memoryCaches()
    const cache = await store.open('mycal-tapped')
    await cache.put('/tapped-link', new Response(JSON.stringify({ url, at })))
    return store
  }
  const link = `https://mycal.example/?check-in=${ID}&week=2026-11-16`
  const NOW = 1_800_000_000_000

  it('is given back once', async () => {
    const store = await kept(link, NOW - 60_000)
    expect(await takeTappedCheckInLink(NOW, store)).toEqual({ blockId: ID, week: '2026-11-16' })
    expect(await takeTappedCheckInLink(NOW, store)).toBeNull()
  })

  it('is dropped once it is older than 15 minutes', async () => {
    const store = await kept(link, NOW - TAPPED_FOR_MS - 1)
    expect(await takeTappedCheckInLink(NOW, store)).toBeNull()
    expect(await takeTappedCheckInLink(NOW, store)).toBeNull() // and forgotten
  })

  it('ignores a link without a check-in, or nothing kept', async () => {
    expect(await takeTappedCheckInLink(NOW, await kept('https://mycal.example/', NOW))).toBeNull()
    expect(await takeTappedCheckInLink(NOW, memoryCaches())).toBeNull()
    expect(await takeTappedCheckInLink(NOW, null)).toBeNull()
  })
})
