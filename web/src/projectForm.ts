// Projects as pure logic (Milestone 10): the project dialog's form, its request, and the lines
// the Projects page shows. ProjectDialog.tsx and ProjectsPage.tsx only render this.
// See web/DESIGN.md, "Projects".

import type { ProjectOut, ProjectRequest, SubtaskOut } from './api'
import { parseDuration, PICK_LENGTH } from './itemForm'
import { addDays, dayName, estimateLabel, time12, toLocal, weekdayShort, type DateString } from './time'

/** One subtask row in the dialog. `key` tells rows apart, since new ones have no id yet. */
export interface SubtaskRow {
  key: string
  id: string | null
  title: string
  estimate: string // "2h", "45m"
}

export interface ProjectForm {
  title: string
  dueDate: DateString
  dueTime: string // "HH:MM"
  inOrder: boolean
  subtasks: SubtaskRow[]
}

export interface ProjectErrors {
  title?: string
  due?: string
  list?: string // about the list as a whole
  rows?: Record<string, { title?: string; estimate?: string }>
}

let nextKey = 0

/** A new empty subtask row. */
export function emptyRow(): SubtaskRow {
  nextKey += 1
  return { key: `new-${nextKey}`, id: null, title: '', estimate: '' }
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
    subtasks: project.subtasks.map((s) => ({ key: s.id, id: s.id, title: s.title, estimate: estimateLabel(s.estimate_min) })),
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
    const problem: { title?: string; estimate?: string } = {}
    if (!row.title.trim()) problem.title = 'Give it a title.'
    if (parseDuration(row.estimate) === null) problem.estimate = PICK_LENGTH
    if (problem.title || problem.estimate) rows[row.key] = problem
  }
  if (Object.keys(rows).length > 0) errors.rows = rows
  return errors
}

export function hasErrors(errors: ProjectErrors): boolean {
  return Boolean(errors.title || errors.due || errors.list || errors.rows)
}

function isPast(date: DateString, time: string, now: string, timezone: string): boolean {
  const current = toLocal(now, timezone)
  const [h, m] = time.split(':').map(Number)
  return date < current.date || (date === current.date && h * 60 + m <= current.minutes)
}

/** The request for a valid form: the subtasks in the order shown. */
export function toProjectRequest(form: ProjectForm): ProjectRequest {
  return {
    title: form.title.trim(),
    deadline_date: form.dueDate,
    deadline_time: form.dueTime,
    in_order: form.inOrder,
    subtasks: form.subtasks.map((row) => ({
      ...(row.id ? { id: row.id } : {}),
      title: row.title.trim(),
      estimate_min: parseDuration(row.estimate),
    })),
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

export type ProjectStatus = 'done' | 'atRisk' | 'onTrack'

export function projectStatus(project: ProjectOut): ProjectStatus {
  if (project.at_risk) return 'atRisk'
  if (project.subtasks.length > 0 && project.done_count === project.subtasks.length) return 'done'
  return 'onTrack'
}

export const STATUS_LABELS: Record<ProjectStatus, string> = { done: 'Done', atRisk: 'At risk', onTrack: 'On track' }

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
 * "Due Wed, Nov 18, 12:00pm" in front when it has its own deadline.
 */
export function subtaskLine(subtask: SubtaskOut, timezone: string): { text: string; attention: boolean } {
  const own = subtask.own_deadline && !subtask.done ? `${dueLine(subtask, timezone)} · ` : ''
  if (subtask.done) return { text: 'Done', attention: false }
  if (subtask.check_in_start) return { text: own + 'Check in: ' + sessionTime(subtask.check_in_start, timezone), attention: false }
  if (subtask.left_over) return { text: own + subtask.left_over, attention: true }
  if (subtask.next_start) {
    const when = sessionTime(subtask.next_start, timezone)
    return { text: own + when + (subtask.locked ? ' · placed by you' : ''), attention: false }
  }
  return { text: own + 'Not placed yet', attention: false }
}

/** "Thu 2:00pm" */
function sessionTime(start: string, timezone: string): string {
  const local = toLocal(start, timezone)
  return `${weekdayShort(local.date)} ${time12(local.minutes)}`
}
