import { describe, expect, it } from 'vitest'
import type { ProjectOut, SubtaskOut } from './api'
import {
  emptyProjectForm,
  hasErrors,
  moveRow,
  progressLines,
  projectFormFrom,
  projectPercent,
  projectStatus,
  subtaskLine,
  toProjectRequest,
  totalLine,
  validateProject,
  type ProjectForm,
} from './projectForm'

const LA = 'America/Los_Angeles'
const NOW = '2026-11-16T17:00:00Z' // Mon 9am in LA

function subtask(changes: Partial<SubtaskOut>): SubtaskOut {
  return {
    id: 's1',
    title: 'Design',
    estimate_min: 120,
    done_min: 0,
    done: false,
    deadline: '2026-11-21T01:00:00Z', // Fri 5pm
    own_deadline: false,
    next_start: null,
    next_end: null,
    locked: false,
    left_over: null,
    check_in_start: null,
    ...changes,
  }
}

function project(changes: Partial<ProjectOut>): ProjectOut {
  return {
    id: 'p1',
    title: 'Lab report',
    deadline: '2026-11-21T01:00:00Z',
    deadline_date: '2026-11-20',
    deadline_time: '17:00:00',
    in_order: true,
    subtasks: [subtask({}), subtask({ id: 's2', title: 'Build', estimate_min: 180 })],
    done_count: 0,
    done_min: 0,
    total_min: 300,
    at_risk: false,
    ...changes,
  }
}

function filled(): ProjectForm {
  return {
    title: 'Lab report',
    dueDate: '2026-11-20',
    dueTime: '17:00',
    inOrder: true,
    subtasks: [
      { key: 'a', id: 's1', title: 'Design', estimate: '2h' },
      { key: 'b', id: null, title: ' Build ', estimate: '1h 30m' },
    ],
  }
}

describe('the project form', () => {
  it('starts due a week out with one empty subtask', () => {
    const form = emptyProjectForm('2026-11-16')
    expect([form.dueDate, form.dueTime, form.inOrder, form.subtasks.length]).toEqual(['2026-11-23', '23:59', false, 1])
  })

  it('fills in from a project', () => {
    const form = projectFormFrom(project({}))
    expect([form.title, form.dueDate, form.dueTime, form.inOrder]).toEqual(['Lab report', '2026-11-20', '17:00', true])
    expect(form.subtasks.map((r) => [r.id, r.title, r.estimate])).toEqual([
      ['s1', 'Design', '2h'],
      ['s2', 'Build', '3h'],
    ])
  })

  it('moves rows up and down, and not past the ends', () => {
    const rows = filled().subtasks
    expect(moveRow(rows, 1, -1).map((r) => r.key)).toEqual(['b', 'a'])
    expect(moveRow(rows, 0, -1)).toBe(rows)
    expect(moveRow(rows, 1, 1)).toBe(rows)
  })

  it('checks the title, the deadline and every subtask', () => {
    expect(hasErrors(validateProject(filled(), NOW, LA))).toBe(false)
    const bad = { ...filled(), title: ' ', dueDate: '2026-11-13', subtasks: [{ key: 'x', id: null, title: '', estimate: 'soon' }] }
    expect(validateProject(bad, NOW, LA)).toEqual({
      title: 'Give the project a title.',
      due: 'That deadline has already passed.',
      rows: { x: { title: 'Give it a title.', estimate: 'Pick a length longer than 0 min.' } },
    })
    expect(validateProject({ ...filled(), subtasks: [] }, NOW, LA).list).toBe('Add at least one subtask.')
    expect(validateProject({ ...filled(), dueDate: '2026-11-13' }, NOW, LA, true).due).toBeUndefined()
  })

  it('sends the subtasks in order, existing ones by id', () => {
    expect(toProjectRequest(filled())).toEqual({
      title: 'Lab report',
      deadline_date: '2026-11-20',
      deadline_time: '17:00',
      in_order: true,
      subtasks: [
        { id: 's1', title: 'Design', estimate_min: 120 },
        { title: 'Build', estimate_min: 90 },
      ],
    })
    expect(totalLine(filled())).toBe('3h 30m in all')
  })
})

describe('the Projects page', () => {
  it('says how far along a project is', () => {
    const half = project({ done_count: 1, done_min: 120 })
    expect(progressLines(half)).toEqual({ label: '1 of 2 subtasks done', minutes: '2h of 5h' })
    expect(projectPercent(half)).toBe(40)
    expect(progressLines(project({ subtasks: [], total_min: 0 }))).toEqual({ label: 'No subtasks yet', minutes: '' })
  })

  it('is at risk when work did not fit, and done when every subtask is', () => {
    expect(projectStatus(project({}))).toBe('onTrack')
    expect(projectStatus(project({ at_risk: true }))).toBe('atRisk')
    expect(projectStatus(project({ done_count: 2 }))).toBe('done')
  })

  it("says what's next for each subtask", () => {
    expect(subtaskLine(subtask({ done: true }), LA)).toEqual({ text: 'Done', attention: false })
    expect(subtaskLine(subtask({ next_start: '2026-11-19T22:00:00Z', locked: true }), LA).text).toBe(
      'Thu 2:00pm · placed by you',
    )
    expect(subtaskLine(subtask({ left_over: "1h won't fit before Fri 5pm" }), LA)).toEqual({
      text: "1h won't fit before Fri 5pm",
      attention: true,
    })
    expect(subtaskLine(subtask({ own_deadline: true, deadline: '2026-11-18T20:00:00Z' }), LA).text).toBe(
      'Due Wed, Nov 18, 12:00pm · Not placed yet',
    )
  })

  it('names a session waiting for a check-in before anything else left to do', () => {
    const waiting = { check_in_start: '2026-11-19T22:00:00Z', next_start: '2026-11-20T17:00:00Z' }
    expect(subtaskLine(subtask(waiting), LA)).toEqual({ text: 'Check in: Thu 2:00pm', attention: false })
    expect(subtaskLine(subtask({ ...waiting, own_deadline: true, deadline: '2026-11-20T20:00:00Z' }), LA).text).toBe(
      'Due Fri, Nov 20, 12:00pm · Check in: Thu 2:00pm',
    )
  })
})
