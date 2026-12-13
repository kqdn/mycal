// Projects as pure logic (Milestone 10): the project dialog's form, its request, and the lines
// the Projects page shows. ProjectDialog.tsx and ProjectsPage.tsx only render this.
// See web/DESIGN.md, "Projects".

import type { ProjectOut, ProjectRequest, SubtaskOut, SubtaskRequest } from './api'
import { parseDuration, PICK_LENGTH } from './itemForm'
import { addDays, dayName, estimateLabel, time12, toLocal, weekdayShort, type DateString } from './time'

/** One subtask row in the dialog. `key` tells rows apart, since new ones have no id yet. */
export interface SubtaskRow {
  key: string
  id: string | null
  title: string
  estimate: string // "2h", "45m"
  split: boolean // split into sessions the planner picks, each from `shortest` to `longest`
  shortest: string // same format; kept while split is off, so turning it back on restores them
  longest: string
  // A longest session set elsewhere (Edit on one of its sessions) on a subtask that isn't split:
  // sent back as is, so saving the project never clears it.
  keptLongest: number | null
  ownDue: boolean // due before the project, at dueDate and dueTime
  dueDate: DateString | ''
  dueTime: string // "HH:MM"
}

/** A split subtask's session lengths before you change them. */
export const DEFAULT_SHORTEST = '30m'
export const DEFAULT_LONGEST = '2h'

export interface ProjectForm {
  title: string
  dueDate: DateString
  dueTime: string // "HH:MM"
  inOrder: boolean
  subtasks: SubtaskRow[]
}

export interface RowErrors {
  title?: string
  estimate?: string
  shortest?: string
  longest?: string
  due?: string
}

export interface ProjectErrors {
  title?: string
  due?: string
  list?: string // about the list as a whole
  rows?: Record<string, RowErrors>
}

let nextKey = 0

/** A new empty subtask row: one session, due with the project. */
export function emptyRow(): SubtaskRow {
  nextKey += 1
  return {
    key: `new-${nextKey}`,
    id: null,
    title: '',
    estimate: '',
    split: false,
    shortest: DEFAULT_SHORTEST,
    longest: DEFAULT_LONGEST,
    keptLongest: null,
    ownDue: false,
    dueDate: '',
    dueTime: '',
  }
}

/** A new project's form: due a week from today at 11:59pm, with one empty subtask. */
export function emptyProjectForm(today: DateString): ProjectForm {
  return { title: '', dueDate: addDays(today, 7), dueTime: '23:59', inOrder: false, subtasks: [emptyRow()] }
}

export function projectFormFrom(project: ProjectOut): ProjectForm {
  return {
    title: project.title,
    dueDate: project.deadline_date,
    dueTime: project.deadline_time.slice(0, 5),
    inOrder: project.in_order,
    subtasks: project.subtasks.map((s) => {
      const split = s.min_chunk_min !== null && s.max_chunk_min !== null
      return {
        key: s.id,
        id: s.id,
        title: s.title,
        estimate: estimateLabel(s.estimate_min),
        split,
        shortest: split ? estimateLabel(s.min_chunk_min!) : DEFAULT_SHORTEST,
        longest: split ? estimateLabel(s.max_chunk_min!) : DEFAULT_LONGEST,
        keptLongest: split ? null : s.max_chunk_min,
        ownDue: s.own_deadline,
        dueDate: s.own_deadline ? s.deadline_date : '',
        dueTime: s.own_deadline ? s.deadline_time.slice(0, 5) : '',
      }
    }),
  }
}

/** Move the row at `index` up (-1) or down (+1). */
export function moveRow(rows: SubtaskRow[], index: number, by: -1 | 1): SubtaskRow[] {
  const to = index + by
  if (to < 0 || to >= rows.length) return rows
  const next = [...rows]
  ;[next[index], next[to]] = [next[to], next[index]]
  return next
}

/**
 * What's wrong with the form, field by field. A passed deadline is fine when editing without changing it
 * (`unchangedDue`), as on the server. `now` is UTC ISO.
 */
export function validateProject(form: ProjectForm, now: string, timezone: string, unchangedDue = false): ProjectErrors {
  const errors: ProjectErrors = {}
  if (!form.title.trim()) errors.title = 'Give the project a title.'
  if (!form.dueDate || !form.dueTime) errors.due = 'Pick a due date and time.'
  else if (!unchangedDue && isPast(form.dueDate, form.dueTime, now, timezone)) errors.due = 'That deadline has already passed.'
  if (form.subtasks.length === 0) errors.list = 'Add at least one subtask.'
  const rows: NonNullable<ProjectErrors['rows']> = {}
  for (const row of form.subtasks) {
    const problem = rowErrors(row, form, now, timezone)
    if (Object.keys(problem).length > 0) rows[row.key] = problem
  }
  if (Object.keys(rows).length > 0) errors.rows = rows
  return errors
}

function rowErrors(row: SubtaskRow, form: ProjectForm, now: string, timezone: string): RowErrors {
  const problem: RowErrors = {}
  if (!row.title.trim()) problem.title = 'Give it a title.'
  if (parseDuration(row.estimate) === null) problem.estimate = PICK_LENGTH
  if (row.split) {
    const shortest = parseDuration(row.shortest)
    const longest = parseDuration(row.longest)
    if (shortest === null) problem.shortest = PICK_LENGTH
    if (longest === null) problem.longest = PICK_LENGTH
    if (shortest !== null && longest !== null && shortest > longest) {
      problem.shortest = "The shortest session can't be longer than the longest."
    }
  }
  if (row.ownDue) {
    if (!row.dueDate || !row.dueTime) problem.due = 'Pick a due date and time.'
    else if (form.dueDate && form.dueTime && `${row.dueDate}T${row.dueTime}` > `${form.dueDate}T${form.dueTime}`) {
      problem.due = "A subtask can't be due after its project."
    } else if (isPast(row.dueDate, row.dueTime, now, timezone)) problem.due = 'That deadline has already passed.'
  }
  return problem
}

/** Every message about a row, for the one error line under it. */
export function rowErrorText(problem: RowErrors): string {
  return [problem.title, problem.estimate, problem.shortest, problem.longest, problem.due].filter(Boolean).join(' ')
}

export function hasErrors(errors: ProjectErrors): boolean {
  return Boolean(errors.title || errors.due || errors.list || errors.rows)
}

function isPast(date: DateString, time: string, now: string, timezone: string): boolean {
  const current = toLocal(now, timezone)
  const [h, m] = time.split(':').map(Number)
  return date < current.date || (date === current.date && h * 60 + m <= current.minutes)
}

/**
 * The request for a valid form: the subtasks in the order shown, each with its session lengths and due
 * time as shown. An existing subtask due with the project is sent the project's due time, which clears
 * an own deadline it had (a subtask can't be due after its project, so the server keeps the earlier).
 */
export function toProjectRequest(form: ProjectForm): ProjectRequest {
  return {
    title: form.title.trim(),
    deadline_date: form.dueDate,
    deadline_time: form.dueTime,
    in_order: form.inOrder,
    subtasks: form.subtasks.map((row): SubtaskRequest => {
      const due = row.ownDue ? { date: row.dueDate, time: row.dueTime } : row.id ? { date: form.dueDate, time: form.dueTime } : null
      return {
        ...(row.id ? { id: row.id } : {}),
        title: row.title.trim(),
        estimate_min: parseDuration(row.estimate),
        max_chunk_min: row.split ? parseDuration(row.longest) : row.keptLongest,
        min_chunk_min: row.split ? parseDuration(row.shortest) : null,
        ...(due ? { deadline_date: due.date as DateString, deadline_time: due.time } : {}),
      }
    }),
  }
}

/** The form's total work: "6h in all". Rows without a valid length don't count. */
export function totalLine(form: ProjectForm): string {
  const total = form.subtasks.reduce((sum, row) => sum + (parseDuration(row.estimate) ?? 0), 0)
  return total > 0 ? `${estimateLabel(total)} in all` : ''
}

// The Projects page

/** "Due Fri, Nov 20, 5:00pm" */
export function dueLine(project: Pick<ProjectOut, 'deadline'>, timezone: string): string {
  const due = toLocal(project.deadline, timezone)
  return `Due ${dayName(due.date)}, ${time12(due.minutes)}`
}

export type ProjectStatus = 'done' | 'overdue' | 'atRisk' | 'onTrack'

/** Done when every subtask is; else overdue once its deadline has passed (`now`, UTC ISO); else at risk or on track. */
export function projectStatus(project: ProjectOut, now: string): ProjectStatus {
  if (project.subtasks.length > 0 && project.done_count === project.subtasks.length) return 'done'
  if (Date.parse(project.deadline) <= Date.parse(now)) return 'overdue'
  if (project.at_risk) return 'atRisk'
  return 'onTrack'
}

export const STATUS_LABELS: Record<ProjectStatus, string> = {
  done: 'Done',
  overdue: 'Overdue',
  atRisk: 'At risk',
  onTrack: 'On track',
}

/** The card's warning line for an overdue or at-risk project, or ''. */
export function statusReason(project: ProjectOut, status: ProjectStatus, timezone: string): string {
  if (status === 'overdue') {
    const due = toLocal(project.deadline, timezone)
    return `It was due ${dayName(due.date)} and isn't done.`
  }
  if (status !== 'atRisk') return ''
  return project.subtasks.some((s) => s.left_over)
    ? "Some of its work doesn't fit before it's due."
    : "Some of its work isn't placed: a session was skipped."
}

/** The bar's label, "1 of 4 subtasks done", and its minutes, "1h of 6h". */
export function progressLines(project: ProjectOut): { label: string; minutes: string } {
  const count = project.subtasks.length
  const label = count === 0 ? 'No subtasks yet' : `${project.done_count} of ${count} ${count === 1 ? 'subtask' : 'subtasks'} done`
  const minutes = project.total_min > 0 ? `${estimateLabel(project.done_min)} of ${estimateLabel(project.total_min)}` : ''
  return { label, minutes }
}

/** How full the bar is, 0 to 100: minutes done of all its work. */
export function projectPercent(project: Pick<ProjectOut, 'done_min' | 'total_min'>): number {
  if (project.total_min <= 0) return 0
  return Math.min(100, Math.round((project.done_min / project.total_min) * 100))
}

/**
 * A subtask's line under its title: "Done", "Check in: Thu 2:00pm" (a session ended without an answer),
 * "1h won't fit before Fri 5pm", "Thu 2:00pm · placed by you", "Not placed yet", and
 * "Due Wed, Nov 18, 12:00pm" in front when it has its own deadline, or "Was due Wed, Nov 18, 12:00pm"
 * (in the attention color) once that has passed (`now`, UTC ISO) and it isn't done.
 */
export function subtaskLine(subtask: SubtaskOut, timezone: string, now: string): { text: string; attention: boolean } {
  if (subtask.done) {
    // "Done Thu, Dec 10" when marked done as a whole (Part B)
    const on = subtask.completed_at ? ` ${dayName(toLocal(subtask.completed_at, timezone).date)}` : ''
    return { text: `Done${on}`, attention: false }
  }
  const logged = subtask.logged_min ? ` · Logged ${estimateLabel(subtask.logged_min)}` : ''
  const withLogged = (line: { text: string; attention: boolean }) => ({ ...line, text: line.text + logged })
  return withLogged(openLine(subtask, timezone, now))
}

function openLine(subtask: SubtaskOut, timezone: string, now: string): { text: string; attention: boolean } {
  const overdue = subtask.own_deadline && Date.parse(subtask.deadline) <= Date.parse(now)
  const due = dueLine(subtask, timezone) // "Due Wed, Nov 18, 12:00pm"
  const own = overdue ? `Was d${due.slice(1)} · ` : subtask.own_deadline ? `${due} · ` : ''
  const line = (text: string, attention: boolean) => ({ text: own + text, attention: attention || overdue })
  if (subtask.check_in_start) return line('Check in: ' + sessionTime(subtask.check_in_start, timezone), false)
  if (subtask.left_over) return line(subtask.left_over, true)
  // Skipped time is never placed again on its own: say so, before (or after) any session still ahead.
  const skipped = subtask.skipped_min ? `${estimateLabel(subtask.skipped_min)} not placed yet` : ''
  if (subtask.next_start) {
    const when = sessionTime(subtask.next_start, timezone)
    const next = when + (subtask.locked ? ' · placed by you' : '')
    return skipped ? line(`${next} · ${skipped}`, true) : line(next, false)
  }
  return skipped ? line(skipped, true) : line('Not placed yet', false)
}

/** "Thu 2:00pm" */
function sessionTime(start: string, timezone: string): string {
  const local = toLocal(start, timezone)
  return `${weekdayShort(local.date)} ${time12(local.minutes)}`
}
