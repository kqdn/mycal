// Types matching GET /api/weeks/{week_start} in solver/src/mycal/api.py.
// All times are UTC ISO strings. Every request goes through apiFetch (auth.ts), which adds the sign-in token.

import { apiFetch } from './auth'
import type { FrameOut, FrameRequest } from './frameForm'
import type { ItemRequest, OnMiss, Preset } from './itemForm'
import type { SeriesRequest } from './repeatForm'
import type { RuleOut, RuleRequest, TargetOut } from './ruleForm'
import type { DateString } from './time'

export interface Block {
  id: string
  item_id: string
  title: string
  start: string
  end: string
  fixed: boolean // an exact event, not work the solver placed
  locked: boolean // moved by hand: the planner keeps it where it is (Milestone 9)
  // The item's sessions in every week, in start order: "Session 2 of 4". Only blocks holding its work
  // count; a missed block is session 0 and shows no number.
  session: number
  sessions: number
  placed_min: number // the item's minutes placed so far, in every week
  estimate_min: number | null // null for an exact-time item
  editable: boolean // whether the edit dialog can change the item (not Custom)
  series_id: string | null // set on an occurrence of a stored series
  occurrence_date?: DateString | null // an occurrence's date, so two of one series can be told apart
  due?: string | null // a "before a deadline" item's deadline (UTC ISO)
  project_id?: string | null // the project a subtask belongs to (Milestone 10)
  project_title?: string | null
  // Check-ins (Milestone 7)
  checkable: boolean
  status: BlockStatus
  done_min: number | null // minutes done, for a done or partly done block
  missed_action: MissedAction | null // what ran on the missed part; null while an Ask waits
  history: boolean // the item has check-in history, so deleting it archives it
  on_miss: OnMiss // what a No does (an exact item's Reschedule comes as Skip)
  kept: number // the item's sessions that started, in every week: deleting it keeps them when it has history
  deleted: boolean // a kept session of a deleted item, shown as a record only
  // "This session" can delete it alone (flexible work with other sessions); canDeleteSession also checks it has no answer yet
  deletes_alone: boolean
  // Completion (Part B): checked off before its planned start, its item marked done as a whole, and
  // whether it can be checked off now though it hasn't started (any session ahead of a subtask).
  early?: boolean
  item_done?: boolean
  finishable?: boolean
}

/** Time a check-off freed (Part B): "Freed 1h Sat 2pm. Pull something earlier?" Nothing re-plans on its own. */
export interface Freed {
  spans: { start: string; end: string }[] // from now on, merged, in order
  minutes: number
  pull: { id: string; title: string; estimate_min: number | null } | null // the project's next subtask to offer
}

export type BlockStatus = 'planned' | 'done' | 'partial' | 'missed' | 'unanswered'
export type MissedAction = Exclude<OnMiss, 'ask'>

/** GET /api/check-ins: a block waiting for an answer, or for a choice about its missed part. */
export interface CheckIn {
  block_id: string
  item_id: string
  title: string
  start: string
  end: string
  fixed: boolean
  status: BlockStatus // planned when not answered yet
  done_min: number | null
  on_miss: OnMiss
  choices: MissedAction[]
  subtask?: boolean // a project's subtask: the check-in offers "Finished the whole subtask" (Part B)
}

/** POST /api/blocks/{id}/check-in */
export interface CheckInRequest {
  answer: 'yes' | 'partly' | 'no'
  done_min?: number
  action?: MissedAction
  accept_shortfall?: boolean
  catch_up?: ItemRequest // the catch-up item as changed in the item dialog
  propose?: boolean // hold it as a proposal to accept or discard (Milestone 8)
  finish?: boolean // "Finished the whole subtask": with Yes, the subtask is done and its sessions ahead go
}

/**
 * POST /api/blocks/{id}/check-in/preview: what an answer would do to the missed time.
 * Nothing is saved. A catch-up comes as the item dialog's fields, with why it is due then.
 */
export interface CheckInPreview {
  action: MissedAction | null // null for Yes, or an Ask with no choice yet
  missed_min: number
  item_title: string
  catch_up: ItemFormOut | null
  due_reason: string | null // "next session", "Project 3 is due", "a week from now"
  recording: boolean // its estimate is the missed time × 1.25 (an exact-time item)
}

/** An "N times a week" item in the week that gets fewer sessions than it needs. */
export interface Shortfall {
  item_id: string
  title: string
  sessions: number
  gets: number
  message: string
}

/** How a series repeats. A days item repeats as a whole week: per_week, with no weekdays. */
export interface RepeatOut {
  id: string
  freq: 'daily' | 'weekly'
  interval: number
  weekdays: number[] // 0 = Monday
  per_week: boolean
  end_date: DateString | null
}

/** Work a proposal leaves over that wasn't left over before, across every week it re-planned. */
export interface LeftOver {
  item_id: string
  title: string
  minutes: number
  message: string // "1h won't fit before Fri 5pm"
}

/** The waiting proposal's version of the week (Milestone 8). */
export interface Proposal {
  summary: string // "Add Essay"
  version: number // sent back with Accept; it moves on when unanswered check-ins are carried into the proposal
  blocks: Block[]
  unscheduled: Week['unscheduled']
  left_over: LeftOver[]
  overlaps: [string, string][] // block ids of fixed events that overlap (double booking)
  other_weeks: { week_start: DateString; changes: number }[] // other re-planned weeks whose blocks change
}

export interface Week {
  week_start: DateString
  timezone: string
  slot_min: number // the planner's slot size; lengths off it are rounded
  blocks: Block[]
  frames: { start: string; end: string }[]
  // `reason` is set when some of the item's work didn't fit, like "1h won't fit before Fri 5pm".
  unscheduled: {
    id: string
    title: string
    estimate_min: number | null
    reason: string | null
    sessions: number
    editable: boolean
    series_id: string | null
    history: boolean
    kept: number
  }[]
  series: RepeatOut[] // how each series with an occurrence in the week repeats
  shortfalls: Shortfall[] // not yet accepted
  proposal?: Proposal | null // set while a proposed change waits for Accept or Discard
  notice?: string | null // said once, like "the proposed change was dropped"
  // Right after a check-off (Part B): the time it freed, and the Undo toast's text ("Marked Write tests done").
  freed?: Freed | null
  undo?: string | null
}

/** GET /api/series/{id}: a stored series in the dialog's terms. Times are "HH:MM:SS". */
export interface SeriesFormOut {
  id: string
  source: string | null
  title: string
  preset: Preset
  start_time: string | null
  end_time: string | null
  weekdays: number[] | null
  deadline_time: string | null
  estimate_min: number | null
  max_chunk_min: number | null
  one_block_per_day: boolean
  keep_length: boolean
  session_min: number | null
  checkable: boolean
  on_miss: OnMiss
  freq: 'daily' | 'weekly'
  interval: number
  repeat_weekdays: number[]
  start_date: DateString
  end_date: DateString | null
  skipped_dates?: DateString[] // from today on: dates whose occurrence was deleted
}

/** GET /api/items/{id}: a stored item in the dialog's terms. Lengths are as typed; times are "HH:MM:SS". */
export interface ItemFormOut {
  id: string
  source: string | null // the week file it was imported from, or null if added in the app
  editable: boolean
  series_id: string | null // set on an occurrence, which can't be made to repeat again
  week_start: DateString // the item's own week for days and every-day items
  title: string
  preset: Preset | 'custom'
  day: DateString | null
  start_time: string | null
  end_time: string | null
  weekdays: number[] | null
  deadline_date: DateString | null
  deadline_time: string | null
  estimate_min: number | null
  max_chunk_min: number | null
  one_block_per_day: boolean
  keep_length: boolean
  session_min: number | null
  checkable: boolean
  on_miss: OnMiss
}

/** Why a request failed: not found (404), a question to confirm (409, like "fewer sessions"), the new plan
 * moved on since it was shown (409 with code "proposal_updated"), or anything else the API refused or could not do. */
export class WeekError extends Error {
  readonly kind: 'missing' | 'confirm' | 'updated' | 'invalid'

  constructor(kind: 'missing' | 'confirm' | 'updated' | 'invalid', message: string) {
    super(message)
    this.kind = kind
  }
}

// Weeks fetched this page session (a stopgap until Milestone 3 storage). The
// promise map shares one request between callers; the plain map lets a render
// read an already-loaded week synchronously, so going back shows no loading flash.
const pending = new Map<DateString, Promise<Week>>()
const loaded = new Map<DateString, Week>()

/** The week from memory, or fetched once. A failed fetch is forgotten, so it retries next time. */
export function loadWeek(weekStart: DateString): Promise<Week> {
  let promise = pending.get(weekStart)
  if (!promise) {
    promise = fetchWeek(weekStart).then(
      (week) => {
        loaded.set(weekStart, week)
        return week
      },
      (error: unknown) => {
        pending.delete(weekStart)
        throw error
      },
    )
    pending.set(weekStart, promise)
  }
  return promise
}

/** An already-loaded week, without waiting. */
export function peekWeek(weekStart: DateString): Week | undefined {
  return loaded.get(weekStart)
}

/** Drop everything in memory. For tests. */
export function clearWeekCache(): void {
  pending.clear()
  loaded.clear()
}

export async function fetchWeek(weekStart: DateString): Promise<Week> {
  const response = await apiFetch(`/api/weeks/${weekStart}`)
  if (response.ok) return response.json()
  throw await failure(response)
}

/** The error for a failed response: the server's `detail` sentence, kind by status. */
async function failure(response: Response): Promise<WeekError> {
  const body = await response.json().catch(() => null)
  const detail = typeof body?.detail === 'string' ? body.detail : response.statusText
  const kind =
    response.status === 404
      ? 'missing'
      : response.status === 409
        ? body?.code === 'proposal_updated'
          ? 'updated'
          : 'confirm'
        : 'invalid'
  return new WeekError(kind, detail || `HTTP ${response.status}`)
}

/**
 * Add an item. The server re-plans and returns the viewed week. Other weeks may
 * have changed too (a deadline item can reach several), so the cache keeps only
 * the returned week. Throws WeekError with the server's message on a 422.
 */
export async function addItem(request: ItemRequest): Promise<Week> {
  const response = await apiFetch('/api/items', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...request, propose: true }),
  })
  if (!response.ok) throw await failure(response)
  const week: Week = await response.json()
  rememberOnly(week)
  return week
}

/** Forget every cached week except this one. */
function rememberOnly(week: Week): void {
  clearWeekCache()
  loaded.set(week.week_start, week)
  pending.set(week.week_start, Promise.resolve(week))
}

/**
 * Delete an item. The server re-plans and returns `week`. Other weeks may have
 * changed too, so the cache keeps only the returned week. A 404 (already gone)
 * throws WeekError with kind 'missing'; other failures carry the server's message.
 */
/** An item as the edit dialog shows it. A 404 (already gone) throws WeekError with kind 'missing'. */
export async function getItem(itemId: string): Promise<ItemFormOut> {
  const response = await apiFetch(`/api/items/${itemId}`)
  if (!response.ok) throw await failure(response)
  return response.json()
}

/**
 * Change an item. The server re-plans and returns `week`; like adding, other
 * weeks may have changed, so the cache keeps only the returned week. Throws
 * WeekError with the server's message on a 422, and kind 'missing' on a 404.
 */
export async function updateItem(itemId: string, request: ItemRequest, week: DateString): Promise<Week> {
  const response = await apiFetch(`/api/items/${itemId}?week=${week}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...request, propose: true }),
  })
  if (!response.ok) throw await failure(response)
  const returned: Week = await response.json()
  rememberOnly(returned)
  return returned
}

export async function deleteItem(itemId: string, week: DateString): Promise<Week> {
  const response = await apiFetch(`/api/items/${itemId}?week=${week}&propose=true`, { method: 'DELETE' })
  if (!response.ok) throw await failure(response)
  const returned: Week = await response.json()
  rememberOnly(returned)
  return returned
}

// Work frames. A change re-plans every week from this one on, so the cache
// keeps only the returned (viewed) week, as for items.

/** GET /api/frames: every work frame, by first weekday then start time. */
export async function listFrames(): Promise<FrameOut[]> {
  const response = await apiFetch('/api/frames')
  if (!response.ok) throw await failure(response)
  return response.json()
}

/** Add a work frame. Throws WeekError with the server's message on a 422 (a week would stop fitting). */
export async function addFrame(request: FrameRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/frames?week=${week}`, 'POST', proposed(request))
}

/** Change a work frame. A 404 (already gone) throws WeekError with kind 'missing'. */
export async function updateFrame(frameId: string, request: FrameRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/frames/${frameId}?week=${week}`, 'PUT', proposed(request))
}

/** Delete a work frame. Refused with a 422 if a week would stop fitting without it. */
export async function deleteFrame(frameId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/frames/${frameId}?week=${week}&propose=true`, 'DELETE')
}

// Rules (constraints). Like work frames, a change re-plans every week from this one on.

/** GET /api/rules: every rule in the dialog's terms. */
export async function listRules(): Promise<RuleOut[]> {
  const response = await apiFetch('/api/rules')
  if (!response.ok) throw await failure(response)
  return response.json()
}

/** GET /api/rules/targets: the items and series a rule can name. */
export async function listTargets(): Promise<TargetOut[]> {
  const response = await apiFetch('/api/rules/targets')
  if (!response.ok) throw await failure(response)
  return response.json()
}

/** Add a rule. Throws WeekError with the server's message on a 422. */
export async function addRule(request: RuleRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/rules?week=${week}`, 'POST', proposed(request))
}

/** Change a rule (its kind stays). A 404 (already gone) throws WeekError with kind 'missing'. */
export async function updateRule(ruleId: string, request: RuleRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/rules/${ruleId}?week=${week}`, 'PUT', proposed(request))
}

/** Delete a rule. Deleting a rule never makes a week stop fitting. */
export async function deleteRule(ruleId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/rules/${ruleId}?week=${week}&propose=true`, 'DELETE')
}

/** A change's body, sent as a proposal: the server holds it until Accept or Discard (Milestone 8). */
function proposed<T extends object>(request: T): T & { propose: true } {
  return { ...request, propose: true }
}

/** Send a change that returns the viewed week, and keep only that week in the cache. */
// Moving blocks by hand (Milestone 9). A move or an unlock comes back as a new plan to accept.

/** POST /api/blocks/{id}/move: put a session at `start` (UTC ISO), keeping its length, and lock it there. */
export async function moveBlock(blockId: string, start: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/blocks/${blockId}/move?week=${week}`, 'POST', { start, propose: true })
}

/**
 * POST /api/blocks/{id}/extend: "+15 min" on a session that started and has no answer yet. It grows by
 * one slot and locks. Saved right away when nothing else moves, else it comes back as a new plan.
 */
export async function extendBlock(blockId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/blocks/${blockId}/extend?week=${week}`, 'POST', { propose: true })
}

/** DELETE /api/blocks/{id}: "This session", one session off its item, with its time. */
export async function deleteBlock(blockId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/blocks/${blockId}?week=${week}&propose=true`, 'DELETE')
}

/** POST /api/blocks/{id}/unlock: hand a locked session back to the planner. */
export async function unlockBlock(blockId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/blocks/${blockId}/unlock?week=${week}`, 'POST', { propose: true })
}

async function sendForWeek(url: string, method: 'POST' | 'PUT' | 'DELETE', body?: unknown): Promise<Week> {
  const response = await apiFetch(url, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw await failure(response)
  const returned: Week = await response.json()
  rememberOnly(returned)
  if (returned.undo || returned.freed) {
    const done: CheckOff = { undo: returned.undo ?? null, freed: returned.freed ?? null, timezone: returned.timezone }
    for (const listener of checkOffListeners) listener(done)
  }
  return returned
}

/** A check-off that just saved (Part B), for the Undo toast and the freed-time question, whichever page made it. */
export interface CheckOff {
  undo: string | null
  freed: Freed | null
  timezone: string
}

const checkOffListeners = new Set<(checkOff: CheckOff) => void>()

/** Hear about every check-off a request saves. Returns the unsubscribe. */
export function onCheckOff(listener: (checkOff: CheckOff) => void): () => void {
  checkOffListeners.add(listener)
  return () => {
    checkOffListeners.delete(listener)
  }
}

// Series (repeating items). Adding or changing one re-plans every week from
// this one on, like a work frame, so the cache keeps only the returned week.

/** Add a repeating item. Throws WeekError with the server's message on a 422. */
export async function addSeries(request: SeriesRequest): Promise<Week> {
  return sendForWeek('/api/series', 'POST', proposed(request))
}

/** Turn a one-off item into a series; the item becomes its occurrence on the item's own date. */
export async function repeatItem(itemId: string, request: SeriesRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/items/${itemId}/repeat?week=${week}`, 'POST', proposed(request))
}

/** A series as the edit dialog shows it. A 404 (already gone) throws WeekError with kind 'missing'. */
export async function getSeries(seriesId: string): Promise<SeriesFormOut> {
  const response = await apiFetch(`/api/series/${seriesId}`)
  if (!response.ok) throw await failure(response)
  return response.json()
}

/** Change a series: occurrences that haven't started are rebuilt, except ones edited by hand. */
export async function updateSeries(seriesId: string, request: SeriesRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/series/${seriesId}?week=${week}`, 'PUT', proposed(request))
}

/**
 * "This and following events" (Milestone 9): the series from `fromDate` on gets the request's fields;
 * the dates before it keep theirs. Comes back as a new plan to accept.
 */
export async function splitSeries(seriesId: string, fromDate: DateString, request: SeriesRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/series/${seriesId}/split?week=${week}`, 'POST', { ...proposed(request), from_date: fromDate })
}

/** End a series: occurrences that haven't started go, past ones stay. */
export async function deleteSeries(seriesId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/series/${seriesId}?week=${week}&propose=true`, 'DELETE')
}

// Check-ins (Milestone 7)

/** GET /api/check-ins: blocks waiting for an answer, earliest first. Also turns old ones into unanswered. */
export async function listCheckIns(): Promise<CheckIn[]> {
  const response = await apiFetch('/api/check-ins')
  if (!response.ok) throw await failure(response)
  return response.json()
}

/** Answer a check-in. A 422 says the missed time can't go anywhere; a 409 asks to accept fewer sessions. */
export async function answerCheckIn(blockId: string, request: CheckInRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/blocks/${blockId}/check-in?week=${week}`, 'POST', request)
}

/** What an answer would do, without saving it. Throws WeekError with the server's sentence on a 422. */
export async function previewCheckIn(blockId: string, request: CheckInRequest): Promise<CheckInPreview> {
  const response = await apiFetch(`/api/blocks/${blockId}/check-in/preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
  })
  if (!response.ok) throw await failure(response)
  return response.json()
}

// Completion (Part B). A check-off saves at once with no re-plan, and comes back with `undo` and `freed`.

/** POST /api/blocks/{id}/uncheck: take back a session's Yes. Work that needs a place comes back as a new plan. */
export async function uncheckBlock(blockId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/blocks/${blockId}/uncheck?week=${week}`, 'POST')
}

/** POST /api/items/{id}/complete: the Projects checkbox, a subtask done as a whole; its sessions ahead go. */
export async function completeSubtask(itemId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/items/${itemId}/complete?week=${week}`, 'POST')
}

/** DELETE /api/items/{id}/complete: uncheck a subtask; its work left comes back as a new plan. */
export async function uncompleteSubtask(itemId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/items/${itemId}/complete?week=${week}`, 'DELETE')
}

/** POST /api/items/{id}/log: time worked outside its sessions; the sessions ahead shrink to match. */
export async function logTime(itemId: string, minutes: number, week: DateString): Promise<Week> {
  return sendForWeek(`/api/items/${itemId}/log?week=${week}`, 'POST', { minutes })
}

/** POST /api/freed/pull: move the item's next session after the freed time into it (a new plan if others move). */
export async function pullIn(span: { start: string; end: string }, itemId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/freed/pull?week=${week}`, 'POST', { ...span, item_id: itemId, propose: true })
}

/** POST /api/undo: put back what the last check-off changed. A 409 says it's too late or changed since. */
export async function undoLast(week: DateString): Promise<Week> {
  return sendForWeek(`/api/undo?week=${week}`, 'POST')
}

/** Save the waiting proposal. A 404 means none waits any more (say, a check-in dropped it). */
/** Accept the new plan as shown (`version`). WeekError 'updated' if it moved on since: show it again first. */
export async function acceptProposal(week: DateString, version: number): Promise<Week> {
  return sendForWeek(`/api/proposal/accept?week=${week}&version=${version}`, 'POST')
}

/** Drop the waiting proposal, changing nothing. */
export async function discardProposal(week: DateString): Promise<Week> {
  return sendForWeek(`/api/proposal/discard?week=${week}`, 'POST')
}

/** Accept that an "N times a week" item gets fewer sessions, hiding its banner. */
export async function acceptShortfall(itemId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/shortfalls/${itemId}/accept?week=${week}`, 'POST')
}

// Projects (Milestone 10). A change comes back as a new plan to accept on the Week page.

/** A subtask in GET /api/projects. */
export interface SubtaskOut {
  id: string
  title: string
  estimate_min: number // its whole work
  done_min: number
  done: boolean
  deadline: string // UTC ISO
  own_deadline: boolean // due before the project is
  deadline_date: DateString // its deadline, local, for the dialog's Due field (shown only when own_deadline)
  deadline_time: string // "HH:MM:SS"
  max_chunk_min: number | null // its longest session
  min_chunk_min: number | null // its shortest session; set means split into sessions the planner picks
  next_start: string | null // its next session that hasn't ended
  next_end: string | null
  locked: boolean // that session was placed by hand
  left_over: string | null // "1h won't fit before Fri 5pm"
  check_in_start: string | null // its earliest ended session still waiting for a check-in
  // The session a click on its row opens the check-in for (that one, else its latest unanswered one, to
  // answer late), and that session's local Monday; null when there's nothing to answer.
  check_in_block_id: string | null
  check_in_week: DateString | null
  completed_at?: string | null // marked done as a whole (Part B), for "Done Thu, Dec 10"
  logged_min?: number // time from Log time, part of done_min
  skipped_min?: number // missed time answered with Skip, never placed again (0 once done)
}

/** GET /api/projects: a project with its subtasks in order and its progress. */
export interface ProjectOut {
  id: string
  title: string
  deadline: string // UTC ISO
  deadline_date: DateString // local, for the dialog
  deadline_time: string // "HH:MM:SS"
  in_order: boolean
  subtasks: SubtaskOut[]
  done_count: number
  done_min: number
  total_min: number
  at_risk: boolean
}

/**
 * A subtask in a project request: an existing one by id, or a new one. Without a deadline a new one is due
 * with the project and an existing one keeps its own; the dialog always sends one for existing rows.
 */
export interface SubtaskRequest {
  id?: string
  title: string
  estimate_min: number | null
  max_chunk_min?: number | null
  min_chunk_min?: number | null
  deadline_date?: DateString
  deadline_time?: string
}

/** POST /api/projects and PUT /api/projects/{id}: the whole project, its subtasks in order. */
export interface ProjectRequest {
  title: string
  deadline_date: DateString
  deadline_time: string
  in_order: boolean
  subtasks: SubtaskRequest[]
}

export async function listProjects(): Promise<ProjectOut[]> {
  const response = await apiFetch('/api/projects')
  if (!response.ok) throw await failure(response)
  return response.json()
}

export async function addProject(request: ProjectRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/projects?week=${week}`, 'POST', proposed(request))
}

export async function updateProject(projectId: string, request: ProjectRequest, week: DateString): Promise<Week> {
  return sendForWeek(`/api/projects/${projectId}?week=${week}`, 'PUT', proposed(request))
}

export async function deleteProject(projectId: string, week: DateString): Promise<Week> {
  return sendForWeek(`/api/projects/${projectId}?week=${week}&propose=true`, 'DELETE')
}
