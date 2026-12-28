import { describe, expect, it } from 'vitest'
import type { Block, Freed } from './api'
import { canCheckOffEarly, canUncheck, freedText, pullQuestion } from './checkOff'

const LA = 'America/Los_Angeles'
const NOW = '2026-11-16T17:00:00Z' // Mon 9am in LA

function freed(changes: Partial<Freed>): Freed {
  return { spans: [{ start: '2026-11-21T22:00:00Z', end: '2026-11-21T23:00:00Z' }], minutes: 60, pull: null, ...changes }
}

type Checked = Pick<Block, 'status' | 'start' | 'finishable' | 'checkable'>

function session(changes: Partial<Checked>): Checked {
  return { status: 'planned', start: '2026-11-19T22:00:00Z', finishable: true, checkable: true, ...changes }
}

describe('freedText', () => {
  it('says how much time and where it starts, in plain words', () => {
    expect(freedText(freed({}), LA)).toBe('That frees up 1h on Sat at 2:00pm.')
  })

  it('counts the other places when the time is in more than one', () => {
    const spans = [
      { start: '2026-11-21T22:00:00Z', end: '2026-11-21T23:00:00Z' },
      { start: '2026-11-23T17:00:00Z', end: '2026-11-23T19:00:00Z' },
    ]
    expect(freedText(freed({ spans, minutes: 180 }), LA)).toBe('That frees up 3h: Sat at 2:00pm and 1 other time.')
  })
})

describe('pullQuestion', () => {
  it("offers the next subtask's session, and nothing when there is none", () => {
    expect(pullQuestion(freed({ pull: { id: 's2', title: 'Build', estimate_min: 180 } }))).toBe('Move your next Build session into it?')
    expect(pullQuestion(freed({}))).toBeNull()
  })
})

describe('canCheckOffEarly', () => {
  it('offers a session ahead the server says can be checked off now', () => {
    expect(canCheckOffEarly(session({}), NOW)).toBe(true)
  })

  it("leaves out one that started, one already answered, one that can't come early, and one without check-ins", () => {
    expect(canCheckOffEarly(session({ start: '2026-11-16T16:00:00Z' }), NOW)).toBe(false)
    expect(canCheckOffEarly(session({ status: 'done' }), NOW)).toBe(false)
    expect(canCheckOffEarly(session({ finishable: false }), NOW)).toBe(false)
    expect(canCheckOffEarly(session({ checkable: false }), NOW)).toBe(false)
  })
})

describe('canUncheck', () => {
  it('takes back a session marked done, not a partly done one or a deleted record', () => {
    expect(canUncheck({ status: 'done', deleted: false })).toBe(true)
    expect(canUncheck({ status: 'partial', deleted: false })).toBe(false)
    expect(canUncheck({ status: 'done', deleted: true })).toBe(false)
  })
})
