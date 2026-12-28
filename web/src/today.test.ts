import { describe, expect, it } from 'vitest'
import type { Block } from './api'
import { blocksOn, dayProgress, dayTitle, rowState, rowSub, sessionsAhead, todayIn } from './today'

const LA = 'America/Los_Angeles'

function block(changes: Partial<Block>): Block {
  return {
    id: 'b1',
    item_id: 'i1',
    title: 'Essay',
    start: '2026-11-17T17:00:00Z', // Tue 9am PST
    end: '2026-11-17T18:00:00Z', // a 1h session
    fixed: false,
    session: 1,
    sessions: 1,
    placed_min: 60,
    estimate_min: 60,
    editable: true,
    series_id: null,
    checkable: true,
    status: 'planned',
    done_min: null,
    missed_action: null,
    history: false,
    kept: 0,
    deleted: false,
    deletes_alone: false,
    locked: false,
    on_miss: 'reschedule',
    ...changes,
  }
}

describe('coming up', () => {
  it('lists sessions on later days that can be checked off now, in order, each once', () => {
    const thu = block({ id: 'thu', finishable: true, start: '2026-11-19T22:00:00Z', end: '2026-11-19T23:00:00Z' })
    const wed = block({ id: 'wed', finishable: true, start: '2026-11-18T17:00:00Z', end: '2026-11-18T18:00:00Z' })
    const today = block({ id: 'today', finishable: true }) // Tue: already on Today's schedule
    const fixed = block({ id: 'fixed', finishable: false, start: '2026-11-19T17:00:00Z' })
    const done = block({ id: 'done', finishable: true, status: 'done', start: '2026-11-20T17:00:00Z' })
    expect(sessionsAhead([thu, wed, today, fixed, done, thu], '2026-11-17', LA).map((b) => b.id)).toEqual(['wed', 'thu'])
  })
})

describe("today's date", () => {
  it("is the planner's local date, not UTC's", () => {
    expect(todayIn(LA, '2026-11-18T06:30:00Z')).toBe('2026-11-17') // Tue 10:30pm in LA
    expect(todayIn(LA, '2026-11-18T08:30:00Z')).toBe('2026-11-18')
  })

  it('titles the page with the whole weekday', () => {
    expect(dayTitle('2026-11-17')).toBe('Tuesday, Nov 17')
  })
})

describe("today's blocks", () => {
  it('keeps the blocks that start today, in start order', () => {
    const late = block({ id: 'late', start: '2026-11-18T03:00:00Z', end: '2026-11-18T04:00:00Z' }) // Tue 7pm
    const early = block({ id: 'early' })
    const tomorrow = block({ id: 'wed', start: '2026-11-18T17:00:00Z', end: '2026-11-18T18:00:00Z' })
    expect(blocksOn([late, tomorrow, early], '2026-11-17', LA).map((b) => b.id)).toEqual(['early', 'late'])
  })
})

describe('the daily bar', () => {
  it('counts done checkable sessions out of all checkable ones', () => {
    const blocks = [
      block({ id: 'a', status: 'done' }),
      block({ id: 'b', status: 'partial', done_min: 30 }),
      block({ id: 'c' }),
      block({ id: 'd', checkable: false }), // nothing to check off
      block({ id: 'e', deleted: true, status: 'done' }), // a deleted item's record
    ]
    expect(dayProgress(blocks)).toEqual({ done: 1, total: 3, label: '1 of 3 sessions done', percent: 33 })
  })

  it('says when everything is done, or when there is nothing to check off', () => {
    expect(dayProgress([block({ status: 'done' }), block({ id: 'b2', status: 'done' })]).label).toBe('All 2 sessions done')
    expect(dayProgress([block({ status: 'done' })]).label).toBe('Today’s session is done')
    expect(dayProgress([block({ checkable: false })])).toEqual({
      done: 0,
      total: 0,
      label: 'Nothing to check off today',
      percent: 0,
    })
  })
})

describe('a row', () => {
  const before = '2026-11-17T16:00:00Z' // Tue 8am, before the 9am block

  it('lets a work session be ticked any time today, and a fixed event once it starts', () => {
    expect(rowState(block({}), before)).toBe('open')
    expect(rowState(block({ fixed: true }), before)).toBe('notYet')
    expect(rowState(block({ fixed: true }), '2026-11-17T17:00:00Z')).toBe('open')
  })

  it('shows an answer, and nothing for a block without check-ins', () => {
    expect(rowState(block({ status: 'done' }), before)).toBe('done')
    expect(rowState(block({ status: 'partial' }), before)).toBe('partial')
    expect(rowState(block({ status: 'unanswered' }), before)).toBe('missed')
    expect(rowState(block({ checkable: false }), before)).toBe('none')
    expect(rowState(block({ deleted: true }), before)).toBe('none')
  })

  it('says what kind of block it is under the title', () => {
    expect(rowSub(block({}))).toBe('1h')
    expect(rowSub(block({ session: 2, sessions: 4 }))).toBe('Session 2 of 4 · 1h')
    expect(rowSub(block({ fixed: true }))).toBe('Fixed')
    expect(rowSub(block({ status: 'partial', done_min: 30 }))).toBe('Partly done: 30m of 1h')
    expect(rowSub(block({ status: 'missed' }))).toBe('Missed')
    expect(rowSub(block({ project_title: 'Lab report' }))).toBe('Lab report · 1h')
  })
})
