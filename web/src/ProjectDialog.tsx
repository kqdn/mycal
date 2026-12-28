import { useEffect, useRef, useState, type FormEvent } from 'react'
import { addProject, deleteProject, updateProject, WeekError, type ProjectOut, type Week } from './api'
import { FieldError } from './fields'
import { ClockPicker, DurationPicker } from './TimePicker'
import { FALLBACK_STEP_MIN } from './timeParts'
import {
  emptyProjectForm,
  emptyRow,
  hasErrors,
  moveRow,
  projectFormFrom,
  rowErrorText,
  toProjectRequest,
  totalLine,
  validateProject,
  type ProjectForm,
  type SubtaskRow,
} from './projectForm'
import { today, type DateString } from './time'

interface Props {
  week: DateString // the week to return, where the new plan shows
  timezone: string
  slotMin: number | null // the planner's slot size, the estimate pickers' minutes step; null before the week loads
  editing?: ProjectOut // set to edit or delete this project
  draft?: ProjectForm // the form as it was when its save came back as a new plan (Back to edit)
  onClose: () => void
  // The change came back as a new plan to accept, with the form for Back to edit (null after a delete).
  onSaved: (week: Week, form: ProjectForm | null) => void
}

const CANT_REACH = "Can't reach the planner. Is uv run mycal-api running?"

/** The New project and Edit project dialog (web/DESIGN.md, "Projects"). Mounted while open. */
export function ProjectDialog({ week, timezone, slotMin, editing, draft, onClose, onSaved }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const titleInput = useRef<HTMLInputElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const cancelDelete = useRef<HTMLButtonElement>(null)
  const [form, setForm] = useState<ProjectForm>(() => draft ?? (editing ? projectFormFrom(editing) : emptyProjectForm(today())))
  const [showErrors, setShowErrors] = useState(false)
  const [saving, setSaving] = useState(false)
  const [serverError, setServerError] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [openedAt] = useState(() => new Date().toISOString())
  const busy = saving || deleting

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    titleInput.current?.focus()
  }, [])

  useEffect(() => {
    if (serverError && body.current) body.current.scrollTop = 0
  }, [serverError])

  useEffect(() => {
    if (confirming) cancelDelete.current?.focus()
  }, [confirming])

  const unchangedDue = editing !== undefined && form.dueDate === editing.deadline_date && form.dueTime === editing.deadline_time.slice(0, 5)
  const errors = validateProject(form, openedAt, timezone, unchangedDue)
  const shown = showErrors ? errors : {}

  function update(changes: Partial<ProjectForm>) {
    setForm((current) => ({ ...current, ...changes }))
  }

  function updateRow(key: string, changes: Partial<SubtaskRow>) {
    setForm((current) => ({ ...current, subtasks: current.subtasks.map((r) => (r.key === key ? { ...r, ...changes } : r)) }))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    if (hasErrors(errors)) {
      setShowErrors(true)
      requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      return
    }
    setSaving(true)
    setServerError(null)
    try {
      const request = toProjectRequest(form)
      const returned = editing ? await updateProject(editing.id, request, week) : await addProject(request, week)
      onSaved(returned, form)
      dialog.current?.close()
    } catch (error) {
      setServerError(error instanceof WeekError ? error.message : CANT_REACH)
      setSaving(false)
    }
  }

  async function remove() {
    if (!editing || busy) return
    setDeleting(true)
    setDeleteError(null)
    try {
      onSaved(await deleteProject(editing.id, week), null)
      dialog.current?.close()
    } catch (error) {
      setDeleteError(error instanceof WeekError ? error.message : CANT_REACH)
      setDeleting(false)
    }
  }

  const total = totalLine(form)

  return (
    <dialog
      ref={dialog}
      className="item-dialog"
      aria-labelledby="project-dialog-title"
      onClose={onClose}
      onCancel={(event) => busy && event.preventDefault()}
    >
      <form onSubmit={submit} noValidate>
        <header className="dialog-header">
          <button type="button" className="text-button" onClick={() => dialog.current?.close()} disabled={busy}>
            Cancel
          </button>
          <h2 id="project-dialog-title" className="dialog-title">
            {editing ? 'Edit project' : 'New project'}
          </h2>
          <button type="submit" className="primary-button" disabled={busy}>
            {saving ? 'Planning...' : editing ? 'Save' : 'Add'}
          </button>
        </header>

        <div className="dialog-body" ref={body}>
          <fieldset className="dialog-fields" disabled={busy}>
            {serverError && (
              <div className="banner" role="alert">
                <p className="banner-title">{editing ? "Couldn't save it" : "Couldn't add it"}</p>
                <p className="banner-body">{serverError}</p>
              </div>
            )}

            <div className="field">
              <label htmlFor="project-title" className="field-label">
                Title
              </label>
              <input
                id="project-title"
                ref={titleInput}
                className={shown.title ? 'text-input invalid' : 'text-input'}
                aria-invalid={shown.title ? true : undefined}
                aria-describedby={shown.title ? 'title-error' : undefined}
                placeholder="Lab report"
                value={form.title}
                onChange={(e) => update({ title: e.target.value })}
                autoComplete="off"
              />
              <FieldError field="title" message={shown.title} />
            </div>

            <div className="field">
              <span className="field-label" id="project-due-label">
                Due
              </span>
              <div className="time-pair" role="group" aria-labelledby="project-due-label">
                <input
                  type="date"
                  aria-label="Due date"
                  aria-invalid={shown.due ? true : undefined}
                  aria-describedby={shown.due ? 'due-error' : undefined}
                  className={shown.due ? 'time-input invalid' : 'time-input'}
                  value={form.dueDate}
                  onChange={(e) => update({ dueDate: e.target.value })}
                />
                <ClockPicker
                  label="Due time"
                  invalid={shown.due !== undefined}
                  step={slotMin ?? FALLBACK_STEP_MIN}
                  value={form.dueTime}
                  onChange={(dueTime) => update({ dueTime })}
                />
              </div>
              <FieldError field="due" message={shown.due} />
              <p className="hint">Every subtask is planned before this.</p>
            </div>

            <div className="field">
              <span className="field-label" id="project-subtasks-label">
                Subtasks
              </span>
              <ol className="subtask-editor" aria-labelledby="project-subtasks-label">
                {form.subtasks.map((row, index) => {
                  const problem = shown.rows?.[row.key] ?? {}
                  const name = row.title.trim() || `Subtask ${index + 1}`
                  return (
                    <li key={row.key} className="subtask-edit-row">
                      <div className="subtask-inputs">
                        <input
                          className={problem.title ? 'text-input invalid' : 'text-input'}
                          aria-label={`Subtask ${index + 1} title`}
                          aria-invalid={problem.title ? true : undefined}
                          placeholder={index === 0 ? 'Design' : 'Next step'}
                          value={row.title}
                          onChange={(e) => updateRow(row.key, { title: e.target.value })}
                          autoComplete="off"
                        />
                        <DurationPicker
                          label={`${name} estimate`}
                          invalid={problem.estimate !== undefined}
                          step={slotMin ?? FALLBACK_STEP_MIN}
                          value={row.estimate}
                          onChange={(estimate) => updateRow(row.key, { estimate })}
                        />
                        <div className="subtask-buttons">
                          <button
                            type="button"
                            className="row-icon-button"
                            aria-label={`Move ${name} up`}
                            disabled={index === 0}
                            onClick={() => update({ subtasks: moveRow(form.subtasks, index, -1) })}
                          >
                            <Arrow direction="up" />
                          </button>
                          <button
                            type="button"
                            className="row-icon-button"
                            aria-label={`Move ${name} down`}
                            disabled={index === form.subtasks.length - 1}
                            onClick={() => update({ subtasks: moveRow(form.subtasks, index, 1) })}
                          >
                            <Arrow direction="down" />
                          </button>
                          <button
                            type="button"
                            className="row-icon-button"
                            aria-label={`Remove ${name}`}
                            onClick={() => update({ subtasks: form.subtasks.filter((r) => r.key !== row.key) })}
                          >
                            <Cross />
                          </button>
                        </div>
                      </div>
                      <div className="subtask-options">
                        {row.split ? (
                          <div className="subtask-option" role="group" aria-label={`${name} sessions`}>
                            <span className="subtask-option-label">Sessions</span>
                            <DurationPicker
                              label={`${name} shortest session`}
                              invalid={problem.shortest !== undefined}
                              step={slotMin ?? FALLBACK_STEP_MIN}
                              value={row.shortest}
                              onChange={(shortest) => updateRow(row.key, { shortest })}
                            />
                            <span className="subtask-option-label">to</span>
                            <DurationPicker
                              label={`${name} longest session`}
                              invalid={problem.longest !== undefined}
                              step={slotMin ?? FALLBACK_STEP_MIN}
                              value={row.longest}
                              onChange={(longest) => updateRow(row.key, { longest })}
                            />
                            <button type="button" className="text-button" onClick={() => updateRow(row.key, { split: false })}>
                              One session
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="text-button"
                            onClick={() => updateRow(row.key, { split: true, keptLongest: null })}
                          >
                            Split into sessions
                          </button>
                        )}
                        {row.ownDue ? (
                          <div className="subtask-option" role="group" aria-label={`${name} due`}>
                            <span className="subtask-option-label">Due</span>
                            <input
                              type="date"
                              aria-label={`${name} due date`}
                              aria-invalid={problem.due ? true : undefined}
                              className={problem.due ? 'time-input invalid' : 'time-input'}
                              value={row.dueDate}
                              onChange={(e) => updateRow(row.key, { dueDate: e.target.value as DateString })}
                            />
                            <ClockPicker
                              label={`${name} due time`}
                              invalid={problem.due !== undefined}
                              step={slotMin ?? FALLBACK_STEP_MIN}
                              value={row.dueTime}
                              onChange={(dueTime) => updateRow(row.key, { dueTime })}
                            />
                            <button type="button" className="text-button" onClick={() => updateRow(row.key, { ownDue: false })}>
                              With the project
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="text-button"
                            onClick={() =>
                              updateRow(row.key, {
                                ownDue: true,
                                dueDate: row.dueDate || form.dueDate,
                                dueTime: row.dueTime || form.dueTime,
                              })
                            }
                          >
                            Set its own due date
                          </button>
                        )}
                      </div>
                      {rowErrorText(problem) && <p className="field-error">{rowErrorText(problem)}</p>}
                    </li>
                  )
                })}
              </ol>
              <button
                type="button"
                className="secondary-button add-button add-subtask"
                onClick={() => update({ subtasks: [...form.subtasks, emptyRow()] })}
              >
                <Plus />
                Add subtask
              </button>
              {shown.list && <p className="field-error">{shown.list}</p>}
              {editing && <p className="hint">Removing a subtask deletes it. Sessions it already had stay as a record.</p>}
            </div>

            <div className="field">
              <div className="switch-card">
                <div className="switch-text">
                  <span className="row-title" id="in-order-label">
                    In order
                  </span>
                  <span className="row-sub">Each subtask starts after the one above it ends.</span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={form.inOrder}
                  aria-labelledby="in-order-label"
                  className="switch"
                  onClick={() => update({ inOrder: !form.inOrder })}
                >
                  <span className="switch-track">
                    <span className="switch-knob" />
                  </span>
                </button>
              </div>
            </div>

            {total && <p className="summary">{total}</p>}
          </fieldset>

          {editing && (
            <div className="dialog-delete">
              {!confirming ? (
                <button type="button" className="secondary-button danger" disabled={busy} onClick={() => setConfirming(true)}>
                  Delete project
                </button>
              ) : (
                <div className="popover-confirm">
                  <div>
                    <p className="confirm-question">Delete {editing.title}?</p>
                    <p className="confirm-detail">Its subtasks and their sessions ahead go. Sessions that already happened stay as a record.</p>
                  </div>
                  <div className="popover-actions">
                    <button
                      ref={cancelDelete}
                      type="button"
                      className="secondary-button"
                      disabled={deleting}
                      onClick={() => {
                        setConfirming(false)
                        setDeleteError(null)
                      }}
                    >
                      Cancel
                    </button>
                    <button type="button" className="secondary-button danger" disabled={deleting} onClick={remove}>
                      {deleting ? 'Deleting...' : 'Delete'}
                    </button>
                  </div>
                  {deleteError && <p className="field-error">{deleteError}</p>}
                </div>
              )}
            </div>
          )}
        </div>
      </form>
    </dialog>
  )
}

function Arrow({ direction }: { direction: 'up' | 'down' }) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
      <path
        d={direction === 'up' ? 'M4 10l4-4 4 4' : 'M4 6l4 4 4-4'}
        fill="none"
        stroke="var(--text)"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

function Cross() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="var(--text-muted)" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

function Plus() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path d="M9 3v12M3 9h12" fill="none" stroke="var(--text)" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}
