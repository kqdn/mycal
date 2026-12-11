import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import type { Block } from './api'
import {
  linkOutcome,
  readCheckInLink,
  rememberCheckInLink,
  takeRememberedCheckInLink,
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
})
