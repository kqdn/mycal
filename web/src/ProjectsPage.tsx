import { useEffect, useRef, useState, type CSSProperties } from 'react'
import {
  completeSubtask,
  listProjects,
  logTime,
  uncompleteSubtask,
  WeekError,
  type ProjectOut,
  type SubtaskOut,
  type Week,
} from './api'
import type { Draft } from './draft'
import { parseDuration } from './itemForm'
import { ProjectDialog } from './ProjectDialog'
import {
  dueLine,
  progressLines,
  projectPercent,
  projectStatus,
  STATUS_LABELS,
  statusReason,
  subtaskLine,
  type ProjectForm,
  type ProjectStatus,
} from './projectForm'
import { estimateLabel, type DateString } from './time'
import { PlacedByYou } from './icons'
import { SettingsButton } from './SettingsButton'
import { usePhone } from './usePhone'

// `at`: when the list came in (UTC ISO), the "now" for what's overdue.
type Loaded =
  | { status: 'loading' }
  | { status: 'ready'; projects: ProjectOut[]; at: string }
  | { status: 'error'; message: string }

const WAITING = 'Accept or Discard the new plan on the Week page first'

/**
 * The Projects page (Milestone 10, web/DESIGN.md "Projects"): every project with its bar, and one
 * project's subtasks. Adding, changing or deleting a project comes back as a new plan, which the
 * Week page shows to accept or discard (`onSaved`).
 */
export function ProjectsPage({
  week,
  timezone,
  slotMin,
  active = true,
  waiting,
  adding,
  onAdded,
  onSaved,
  resume,
  onResumed,
  onSettings,
  onCheckIn,
  reload = 0,
  onChecked,
}: {
  week: DateString // the week a change returns, where its new plan shows
  timezone: string
  slotMin: number | null // the planner's slot size; null before the week loads
  active?: boolean // shown (the phone's pager keeps it mounted off screen); coming back loads the projects again
  waiting: boolean // a new plan waits on the Week page
  adding: boolean // the top bar's New project was pressed
  onAdded: () => void // the New project dialog closed
  onSaved: (week: Week, draft: Draft | null) => void // with the form for Back to edit (null after a delete)
  resume?: Draft | null // Back to edit: open this project's dialog as it was
  onResumed?: () => void
  onSettings: () => void // the phone layout's gear
  onCheckIn: (blockId: string, week: DateString) => void // a subtask's row: open that session's check-in on Week
  reload?: number // bumped when something changed elsewhere (Undo), so the list loads again
  onChecked: (week: Week) => void // a check-off saved with no new plan (Part B): the week as it is now
}) {
  const phone = usePhone()
  const [loaded, setLoaded] = useState<Loaded>({ status: 'loading' })
  const [openId, setOpenId] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null) // the subtask a check-off or Log time is saving
  const [problem, setProblem] = useState<{ title: string; body: string } | null>(null)
  const [logging, setLogging] = useState<{ id: string; text: string } | null>(null) // Log time's open field
  const [logError, setLogError] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0) // bumped after a check-off here, so the list loads again
  const [editing, setEditing] = useState<ProjectOut | null>(null)
  // Back to edit: the dialog reopens with the form as it was, for a new project or the one edited.
  const [resumed, setResumed] = useState<{ editing?: ProjectOut; form: ProjectForm } | null>(() =>
    resume?.kind === 'project' ? { editing: resume.editing, form: resume.form } : null,
  )

  useEffect(() => {
    if (resume) onResumed?.()
  }, [resume, onResumed])

  // Loaded on mount, and again each time the page is shown (the phone's pager keeps it mounted), keeping
  // what's shown until the fresh list comes in.
  // `reload` and `refresh` (a check-off, or Undo in the check-off bar) load it again too.
  const fetched = useRef(false)
  useEffect(() => {
    if (!active && fetched.current) return
    fetched.current = true
    let current = true
    listProjects()
      .then((projects) => current && setLoaded({ status: 'ready', projects, at: new Date().toISOString() }))
      .catch((error: unknown) => {
        const message = error instanceof WeekError ? error.message : 'Start it with uv run mycal-api in solver/.'
        if (current) setLoaded({ status: 'error', message })
      })
    return () => {
      current = false
    }
  }, [active, reload, refresh])

  const projects = loaded.status === 'ready' ? loaded.projects : []
  const loadedAt = loaded.status === 'ready' ? loaded.at : ''
  const open = projects.find((p) => p.id === openId) ?? null

  /** A check-off from this page (Part B): saved with no re-plan, so the page stays here and loads again. A
   * change that comes back as a new plan (unchecking) goes to the Week page, like any project change. */
  async function change(subtask: SubtaskOut, send: () => Promise<Week>, failed: string): Promise<boolean> {
    setBusy(subtask.id)
    setProblem(null)
    try {
      const week = await send()
      if (week.proposal) onSaved(week, null)
      else onChecked(week)
      setRefresh((n) => n + 1)
      return true
    } catch (error) {
      setProblem({ title: failed, body: error instanceof WeekError ? error.message : "Can't reach the planner." })
      return false
    } finally {
      setBusy(null)
    }
  }

  const complete = (subtask: SubtaskOut) =>
    change(subtask, () => completeSubtask(subtask.id, week), `Couldn't mark ${subtask.title} done`)
  const uncomplete = (subtask: SubtaskOut) =>
    change(subtask, () => uncompleteSubtask(subtask.id, week), `Couldn't uncheck ${subtask.title}`)

  async function log(subtask: SubtaskOut) {
    const minutes = logging ? parseDuration(logging.text) : null
    if (minutes === null) {
      setLogError('Enter the time worked, like 30m or 1h 15m.')
      return
    }
    setLogError(null)
    if (await change(subtask, () => logTime(subtask.id, minutes, week), `Couldn't log time on ${subtask.title}`)) {
      setLogging(null)
    }
  }

  return (
    <main className="content">
      <div className="title-row">
        <div className="title-block">
          {open ? (
            <button type="button" className="back-link" onClick={() => setOpenId(null)}>
              <Chevron />
              All projects
            </button>
          ) : (
            <span className="eyebrow">Your planner</span>
          )}
          <h1 className="page-title">{open ? open.title : 'Projects'}</h1>
          {/* Phone layout: the due date and status sit under the title, after the prototype. */}
          {open && phone && <DueLine project={open} timezone={timezone} now={loadedAt} />}
        </div>
        {open && !phone && (
          <button
            type="button"
            className="secondary-button"
            disabled={waiting}
            title={waiting ? WAITING : undefined}
            onClick={() => setEditing(open)}
          >
            Edit project
          </button>
        )}
        <SettingsButton onClick={onSettings} />
      </div>

      <div className="today-column">
        {waiting && (
          <div className="banner" role="status">
            <div>
              <p className="banner-title">A new plan is waiting</p>
              <p className="banner-body">Accept or discard it on the Week page before changing projects.</p>
            </div>
          </div>
        )}
        {problem && (
          <div className="banner" role="status">
            <div>
              <p className="banner-title">{problem.title}</p>
              <p className="banner-body">{problem.body}</p>
            </div>
            <button type="button" className="banner-close" aria-label="Dismiss" onClick={() => setProblem(null)}>
              ×
            </button>
          </div>
        )}
        {loaded.status === 'loading' && <p className="loading">Loading...</p>}
        {loaded.status === 'error' && (
          <div className="banner" role="status">
            <div>
              <p className="banner-title">Couldn't load projects</p>
              <p className="banner-body">{loaded.message}</p>
            </div>
          </div>
        )}

        {loaded.status === 'ready' && !open && (
          <section aria-label="Projects">
            {projects.length === 0 ? (
              <ul className="list-card">
                <li className="empty-row">No projects yet. A project is work split into subtasks that share one deadline.</li>
              </ul>
            ) : (
              <ul className="project-list">
                {projects.map((project) => (
                  <li key={project.id}>
                    <button type="button" className="project-card" onClick={() => setOpenId(project.id)}>
                      <ProjectSummary project={project} timezone={timezone} now={loadedAt} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {open && (
          <>
            <div className="project-card static">
              <ProjectSummary project={open} timezone={timezone} now={loadedAt} head={!phone} />
            </div>
            {phone && (
              <button
                type="button"
                className="secondary-button edit-project-wide"
                disabled={waiting}
                title={waiting ? WAITING : undefined}
                onClick={() => setEditing(open)}
              >
                Edit project
              </button>
            )}
            <section aria-labelledby="subtasks-label">
              <h2 id="subtasks-label" className="section-label">
                Subtasks{open.in_order ? ' · in order' : ''}
              </h2>
              {open.subtasks.length === 0 ? (
                <ul className="list-card">
                  <li className="empty-row">No subtasks yet. Add them with Edit project.</li>
                </ul>
              ) : (
                <ol className="list-card subtask-list">
                  {open.subtasks.flatMap((subtask) => {
                    const line = subtaskLine(subtask, timezone, loadedAt)
                    const checkIn = subtask.check_in_block_id && subtask.check_in_week
                      ? { blockId: subtask.check_in_block_id, week: subtask.check_in_week }
                      : null
                    const classes = ['list-row', 'subtask-row']
                    if (subtask.done) classes.push('done')
                    if (checkIn) classes.push('openable')
                    // Part B: the circle marks the whole subtask done, or unchecks one marked done.
                    // A subtask done by its sessions alone (no completed_at) is unchecked on its sessions.
                    const uncheckable = subtask.done && Boolean(subtask.completed_at)
                    const circleBlocked = waiting || busy !== null || (subtask.done && !uncheckable)
                    const rows = [
                      <li key={subtask.id} className={classes.join(' ')}>
                        {checkIn && (
                          <button
                            type="button"
                            className="row-cover"
                            aria-label={`Check in on ${subtask.title}`}
                            disabled={waiting}
                            title={waiting ? WAITING : undefined}
                            onClick={() => onCheckIn(checkIn.blockId, checkIn.week)}
                          />
                        )}
                        <button
                          type="button"
                          className="check-circle subtask-circle"
                          aria-label={subtask.done ? `Uncheck ${subtask.title}` : `Mark ${subtask.title} done`}
                          title={waiting ? WAITING : subtask.done && !uncheckable ? 'Uncheck its sessions on the Week page' : undefined}
                          disabled={circleBlocked}
                          onClick={() => (subtask.done ? uncomplete(subtask) : complete(subtask))}
                        >
                          {subtask.done ? (
                            <span className="check-done" aria-hidden="true">
                              <svg width="14" height="14" viewBox="0 0 24 24">
                                <path d="M5 12l4 4 10-10" fill="none" stroke="var(--accent-contrast)" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                              </svg>
                            </span>
                          ) : (
                            <span className="check-ring" aria-hidden="true" />
                          )}
                        </button>
                        <div className="row-text subtask-text">
                          <span className="row-title">{subtask.title}</span>
                          <span className={line.attention ? 'row-sub row-reason' : 'row-sub'}>{line.text}</span>
                        </div>
                        {subtask.locked && !subtask.done && <PlacedByYou />}
                        {!subtask.done && (
                          <button
                            type="button"
                            className="text-button subtask-log"
                            disabled={waiting || busy !== null}
                            title={waiting ? WAITING : undefined}
                            onClick={() => setLogging({ id: subtask.id, text: '' })}
                          >
                            Log time
                          </button>
                        )}
                        <span className="subtask-minutes">
                          {subtask.done_min > 0 && !subtask.done
                            ? `${estimateLabel(subtask.done_min)} of ${estimateLabel(subtask.estimate_min)}`
                            : estimateLabel(subtask.estimate_min)}
                        </span>
                      </li>,
                    ]
                    if (logging?.id === subtask.id) {
                      rows.push(
                        <li key={`${subtask.id}-log`} className="list-row log-row">
                          <form
                            className="log-form"
                            onSubmit={(event) => {
                              event.preventDefault()
                              log(subtask)
                            }}
                          >
                            <label className="log-label" htmlFor={`log-${subtask.id}`}>
                              Time worked on {subtask.title}
                            </label>
                            <input
                              id={`log-${subtask.id}`}
                              className="text-input log-input"
                              inputMode="text"
                              placeholder="30m"
                              autoFocus
                              value={logging.text}
                              onChange={(event) => setLogging({ id: subtask.id, text: event.target.value })}
                            />
                            <button type="submit" className="secondary-button" disabled={busy !== null}>
                              {busy === subtask.id ? 'Logging...' : 'Log'}
                            </button>
                            <button type="button" className="secondary-button" onClick={() => setLogging(null)}>
                              Cancel
                            </button>
                          </form>
                          {logError && <p className="field-error">{logError}</p>}
                        </li>,
                      )
                    }
                    return rows
                  })}
                </ol>
              )}
            </section>
          </>
        )}
      </div>

      {(adding || editing || resumed) && (
        <ProjectDialog
          key={resumed ? 'resumed' : (editing?.id ?? 'new')}
          week={week}
          timezone={timezone}
          slotMin={slotMin}
          editing={resumed ? resumed.editing : (editing ?? undefined)}
          draft={resumed?.form}
          onClose={() => {
            setEditing(null)
            setResumed(null)
            onAdded()
          }}
          onSaved={(saved, form) => {
            const shown = resumed ? resumed.editing : (editing ?? undefined)
            onSaved(saved, form ? { kind: 'project', editing: shown, form } : null)
          }}
        />
      )}
    </main>
  )
}

const PILL: Record<ProjectStatus, string> = {
  done: 'status-pill done',
  overdue: 'status-pill at-risk', // needs you, like At risk
  atRisk: 'status-pill at-risk',
  onTrack: 'status-pill',
}

/** A project's due date and status pill, under its title on a phone. */
function DueLine({ project, timezone, now }: { project: ProjectOut; timezone: string; now: string }) {
  const status = projectStatus(project, now)
  return (
    <span className="project-due-line">
      <span>{dueLine(project, timezone)}</span>
      <span className={PILL[status]}>{STATUS_LABELS[status]}</span>
    </span>
  )
}

/** A project's card: its title, due date and status (`head`, left out where the page title shows them), then its bar. */
function ProjectSummary({
  project,
  timezone,
  now,
  head = true,
}: {
  project: ProjectOut
  timezone: string
  now: string
  head?: boolean
}) {
  const status = projectStatus(project, now)
  const reason = statusReason(project, status, timezone)
  const { label, minutes } = progressLines(project)
  return (
    <>
      {head && (
        <span className="project-head">
          <span className="row-text">
            <span className="row-title">{project.title}</span>
            <span className="row-sub">{dueLine(project, timezone)}</span>
          </span>
          <span className={PILL[status]}>{STATUS_LABELS[status]}</span>
        </span>
      )}
      <span className="project-progress">
        <span className="progress-label-row">
          <span className="project-progress-label">{label}</span>
          {minutes && <span className="row-sub">{minutes}</span>}
        </span>
        {project.total_min > 0 && (
          <span
            className="progress-track"
            role="progressbar"
            aria-label={`${project.title} progress`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={projectPercent(project)}
          >
            <span
              className="progress-fill graded"
              style={{ width: `${projectPercent(project)}%`, '--percent': Math.max(1, projectPercent(project)) } as CSSProperties}
            />
          </span>
        )}
        {reason && <span className="row-sub row-reason">{reason}</span>}
      </span>
    </>
  )
}

function Chevron() {
  return (
    <svg width="16" height="16" viewBox="0 0 18 18" aria-hidden="true">
      <path d="M11 4 6 9l5 5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}
