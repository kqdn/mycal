import { describe, expect, it } from 'vitest'
import type { ProjectOut, SubtaskOut } from './api'
import {
  emptyProjectForm,
  emptyRow,
  hasErrors,
  moveRow,
  progressLines,
  projectFormFrom,
  projectPercent,
  projectStatus,
  statusReason,
  subtaskLine,
  toProjectRequest,
  totalLine,
  validateProject,
  type ProjectForm,
  type SubtaskRow,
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
    deadline_date: '2026-11-20',
    deadline_time: '17:00:00',
    max_chunk_min: null,
    min_chunk_min: null,
    next_start: null,
    next_end: null,
    locked: false,
    left_over: null,
    check_in_start: null,
    check_in_block_id: null,
    check_in_week: null,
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

function row(changes: Partial<SubtaskRow>): SubtaskRow {
  return { ...emptyRow(), ...changes }
}

function filled(): ProjectForm {
  return {
    title: 'Lab report',
    dueDate: '2026-11-20',
    dueTime: '17:00',
    inOrder: true,
    subtasks: [
      row({ key: 'a', id: 's1', title: 'Design', estimate: '2h' }),
      row({ key: 'b', id: null, title: ' Build ', estimate: '1h 30m' }),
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
    const bad = { ...filled(), title: ' ', dueDate: '2026-11-13', subtasks: [row({ key: 'x', title: '', estimate: 'soon' })] }
    expect(validateProject(bad, NOW, LA)).toEqual({
      title: 'Give the project a title.',
      due: 'That deadline has already passed.',
      rows: { x: { title: 'Give it a title.', estimate: 'Pick a length longer than 0 min.' } },
    })
    expect(validateProject({ ...filled(), subtasks: [] }, NOW, LA).list).toBe('Add at least one subtask.')
    expect(validateProject({ ...filled(), dueDate: '2026-11-13' }, NOW, LA, true).due).toBeUndefined()
  })

  it('sends the subtasks in order, existing ones by id and due with the project', () => {
    expect(toProjectRequest(filled())).toEqual({
      title: 'Lab report',
      deadline_date: '2026-11-20',
      deadline_time: '17:00',
      in_order: true,
      subtasks: [
        {
          id: 's1', title: 'Design', estimate_min: 120, max_chunk_min: null, min_chunk_min: null,
          deadline_date: '2026-11-20', deadline_time: '17:00',
        },
        { title: 'Build', estimate_min: 90, max_chunk_min: null, min_chunk_min: null },
      ],
    })
    expect(totalLine(filled())).toBe('3h 30m in all')
  })

  it('fills in session lengths and an own due date, and sends them back', () => {
    const editing = project({
      subtasks: [
        subtask({ min_chunk_min: 45, max_chunk_min: 90 }),
        subtask({ id: 's2', title: 'Build', max_chunk_min: 60, own_deadline: true, deadline_date: '2026-11-18', deadline_time: '12:00:00' }),
      ],
    })
    const form = projectFormFrom(editing)
    const [design, build] = form.subtasks
    expect([design.split, design.shortest, design.longest, design.keptLongest]).toEqual([true, '45m', '1h 30m', null])
    expect([build.split, build.shortest, build.longest, build.keptLongest]).toEqual([false, '30m', '2h', 60])
    expect([build.ownDue, build.dueDate, build.dueTime]).toEqual([true, '2026-11-18', '12:00'])

    const [designOut, buildOut] = toProjectRequest(form).subtasks
    expect([designOut.min_chunk_min, designOut.max_chunk_min]).toEqual([45, 90])
    // A longest session set on its own sessions stays, so saving the project never clears it.
    expect([buildOut.min_chunk_min, buildOut.max_chunk_min, buildOut.deadline_date, buildOut.deadline_time]).toEqual([
      null, 60, '2026-11-18', '12:00',
    ])
  })

  it('sends a split row with its lengths and a new row due earlier with its own date', () => {
    const form = { ...filled(), subtasks: [row({ key: 'n', title: 'Build', estimate: '3h', split: true, ownDue: true, dueDate: '2026-11-19', dueTime: '09:00' })] }
    expect(toProjectRequest(form).subtasks).toEqual([
      { title: 'Build', estimate_min: 180, max_chunk_min: 120, min_chunk_min: 30, deadline_date: '2026-11-19', deadline_time: '09:00' },
    ])
  })

  it('checks session lengths and an own due date', () => {
    const rows = [
      row({ key: 'short', title: 'A', estimate: '1h', split: true, shortest: '2h', longest: '1h' }),
      row({ key: 'blank', title: 'B', estimate: '1h', split: true, shortest: '', longest: 'x' }),
      row({ key: 'late', title: 'C', estimate: '1h', ownDue: true, dueDate: '2026-11-21', dueTime: '09:00' }),
      row({ key: 'past', title: 'D', estimate: '1h', ownDue: true, dueDate: '2026-11-15', dueTime: '09:00' }),
      row({ key: 'none', title: 'E', estimate: '1h', ownDue: true }),
      row({ key: 'off', title: 'F', estimate: '1h', split: false, shortest: '', ownDue: false, dueDate: '2026-11-21', dueTime: '09:00' }),
    ]
    expect(validateProject({ ...filled(), subtasks: rows }, NOW, LA).rows).toEqual({
      short: { shortest: "The shortest session can't be longer than the longest." },
      blank: { shortest: 'Pick a length longer than 0 min.', longest: 'Pick a length longer than 0 min.' },
      late: { due: "A subtask can't be due after its project." },
      past: { due: 'That deadline has already passed.' },
      none: { due: 'Pick a due date and time.' },
    })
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
    expect(projectStatus(project({}), NOW)).toBe('onTrack')
    expect(projectStatus(project({ at_risk: true }), NOW)).toBe('atRisk')
    expect(projectStatus(project({ done_count: 2 }), NOW)).toBe('done')
  })

  it('is overdue once its deadline passes with work left, whatever was placed', () => {
    const after = '2026-11-21T02:00:00Z' // Fri 6pm, an hour after it was due
    expect(projectStatus(project({}), after)).toBe('overdue')
    expect(projectStatus(project({ at_risk: true }), after)).toBe('overdue')
    expect(projectStatus(project({ done_count: 2 }), after)).toBe('done')
    expect(statusReason(project({}), 'overdue', LA)).toBe("It was due Fri, Nov 20 and isn't done.")
    const tight = project({ subtasks: [subtask({ left_over: "1h won't fit before Fri 5pm" })] })
    expect(statusReason(tight, 'atRisk', LA)).toBe("Some of its work doesn't fit before it's due.")
    const skipped = project({ subtasks: [subtask({ skipped_min: 60 })] })
    expect(statusReason(skipped, 'atRisk', LA)).toBe("Some of its work isn't placed: a session was skipped.")
    expect(statusReason(project({}), 'onTrack', LA)).toBe('')
  })

  it("says what's next for each subtask", () => {
    expect(subtaskLine(subtask({ done: true }), LA, NOW)).toEqual({ text: 'Done', attention: false })
    expect(subtaskLine(subtask({ next_start: '2026-11-19T22:00:00Z', locked: true }), LA, NOW).text).toBe(
      'Thu 2:00pm · placed by you',
    )
    expect(subtaskLine(subtask({ left_over: "1h won't fit before Fri 5pm" }), LA, NOW)).toEqual({
      text: "1h won't fit before Fri 5pm",
      attention: true,
    })
    expect(subtaskLine(subtask({ own_deadline: true, deadline: '2026-11-18T20:00:00Z' }), LA, NOW).text).toBe(
      'Due Wed, Nov 18, 12:00pm · Not placed yet',
    )
  })

  it('says a subtask past its own deadline was due, in the attention color', () => {
    const late = subtask({ own_deadline: true, deadline: '2026-11-18T20:00:00Z', check_in_start: '2026-11-18T17:00:00Z' })
    expect(subtaskLine(late, LA, '2026-11-19T17:00:00Z')).toEqual({
      text: 'Was due Wed, Nov 18, 12:00pm · Check in: Wed 9:00am',
      attention: true,
    })
    expect(subtaskLine({ ...late, done: true }, LA, '2026-11-19T17:00:00Z')).toEqual({ text: 'Done', attention: false })
  })

  it('says when a subtask was marked done, and the time logged on one still open', () => {
    const marked = subtask({ done: true, completed_at: '2026-12-11T03:00:00Z' }) // Thu Dec 10, 7pm in LA
    expect(subtaskLine(marked, LA, NOW)).toEqual({ text: 'Done Thu, Dec 10', attention: false })
    const logged = subtask({ logged_min: 30, next_start: '2026-11-19T22:00:00Z' })
    expect(subtaskLine(logged, LA, NOW).text).toBe('Thu 2:00pm · Logged 30m')
    expect(subtaskLine({ ...marked, logged_min: 30 }, LA, NOW).text).toBe('Done Thu, Dec 10')
  })

  it('says how much skipped time is not placed, in the attention color', () => {
    expect(subtaskLine(subtask({ skipped_min: 60 }), LA, NOW)).toEqual({ text: '1h not placed yet', attention: true })
    expect(subtaskLine(subtask({ skipped_min: 30, next_start: '2026-11-19T22:00:00Z' }), LA, NOW)).toEqual({
      text: 'Thu 2:00pm · 30m not placed yet',
      attention: true,
    })
    expect(subtaskLine(subtask({ skipped_min: 0 }), LA, NOW)).toEqual({ text: 'Not placed yet', attention: false })
  })

  it('names a session waiting for a check-in before anything else left to do', () => {
    const waiting = { check_in_start: '2026-11-19T22:00:00Z', next_start: '2026-11-20T17:00:00Z' }
    expect(subtaskLine(subtask(waiting), LA, NOW)).toEqual({ text: 'Check in: Thu 2:00pm', attention: false })
    expect(subtaskLine(subtask({ ...waiting, own_deadline: true, deadline: '2026-11-20T20:00:00Z' }), LA, NOW).text).toBe(
      'Due Fri, Nov 20, 12:00pm · Check in: Thu 2:00pm',
    )
  })
})
