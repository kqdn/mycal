// The Today view as pure logic (Milestone 10): which blocks are today's, the
// daily bar, and what each row shows. TodayPage.tsx only renders this.
// See web/DESIGN.md, "Today view".

import type { Block } from './api'
import { lengthMin } from './checkIn'
import { estimateLabel, toLocal, type DateString } from './time'

/** Today's date in the planner's timezone (not the browser's), from a UTC ISO `now`. */
export function todayIn(timezone: string, now: string): DateString {
  return toLocal(now, timezone).date
}

/** The page title: "Tuesday, Nov 17" */
export function dayTitle(date: DateString): string {
  return new Date(`${date}T00:00:00Z`).toLocaleDateString('en-US', {
    timeZone: 'UTC',
    weekday: 'long',
    month: 'short',
    day: 'numeric',
  })
}

/** The blocks that start on `date` in `timezone`, in start order. */
export function blocksOn(blocks: Block[], date: DateString, timezone: string): Block[] {
  return blocks
    .filter((b) => toLocal(b.start, timezone).date === date)
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start) || a.title.localeCompare(b.title))
}

/**
 * "Coming up" (Part B): sessions after `date` that can be checked off now (any session ahead of a subtask),
 * from every week given, in start order, each once. Work is often finished before its session comes.
 */
export function sessionsAhead(blocks: Block[], date: DateString, timezone: string): Block[] {
  const seen = new Set<string>()
  return blocks
    .filter((b) => {
      if (seen.has(b.id) || !b.finishable || b.status !== 'planned' || toLocal(b.start, timezone).date <= date) return false
      seen.add(b.id)
      return true
    })
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start) || a.title.localeCompare(b.title))
}

export interface DayProgress {
  done: number // checkable sessions done (partly done ones don't count)
  total: number // checkable sessions today
  label: string // "2 of 5 sessions done"
  percent: number // 0 to 100, for the bar
}

/** The daily bar: today's checkable sessions that are done, out of all of them. */
export function dayProgress(blocks: Block[]): DayProgress {
  const counted = blocks.filter((b) => b.checkable && !b.deleted)
  const total = counted.length
  const done = counted.filter((b) => b.status === 'done').length
  const percent = total === 0 ? 0 : Math.round((done / total) * 100)
  let label: string
  if (total === 0) label = 'Nothing to check off today'
  else if (done === total) label = total === 1 ? 'Today’s session is done' : `All ${total} sessions done`
  else label = `${done} of ${total} ${total === 1 ? 'session' : 'sessions'} done`
  return { done, total, label, percent }
}

/**
 * What a row's right side shows:
 * - open: a circle that marks it done (a work session any time today, a fixed event once it starts)
 * - notYet: a fixed event that hasn't started, so its circle waits
 * - done, partial, missed: answered, shown with a button to change the answer
 * - none: not checkable, or a deleted item's record
 */
export type RowState = 'open' | 'notYet' | 'done' | 'partial' | 'missed' | 'none'

export function rowState(block: Block, now: string): RowState {
  if (!block.checkable || block.deleted) return 'none'
  switch (block.status) {
    case 'done':
      return 'done'
    case 'partial':
      return 'partial'
    case 'missed':
    case 'unanswered':
      return 'missed'
    case 'planned':
      return block.fixed && Date.parse(block.start) > Date.parse(now) ? 'notYet' : 'open'
  }
}

/**
 * The row's second line: "Fixed", "Session 2 of 4 · 1h", "Partly done: 30m of 1h", "Missed", with a
 * subtask's project in front: "Lab report · 2h".
 */
export function rowSub(block: Block): string {
  const length = estimateLabel(lengthMin(block))
  switch (block.status) {
    case 'partial':
      return `Partly done: ${estimateLabel(block.done_min ?? 0)} of ${length}`
    case 'missed':
      return 'Missed'
    case 'unanswered':
      return 'No answer'
  }
  if (block.fixed) return 'Fixed'
  const work = block.sessions > 1 ? `Session ${block.session} of ${block.sessions} · ${length}` : length
  return block.project_title ? `${block.project_title} · ${work}` : work
}

/** Why a circle can't be ticked yet, for its tooltip. */
export const NOT_YET = 'You can check it off once it starts'
