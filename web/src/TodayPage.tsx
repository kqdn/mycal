import { useEffect, useState } from 'react'
import { answerCheckIn, loadWeek, peekWeek, WeekError, type Block, type CheckIn, type Week } from './api'
import { CheckInBanner } from './CheckInBanner'
import { CheckInDialog } from './CheckInDialog'
import { canCheckIn, targetFromBlock, type CheckInTarget } from './checkIn'
import { PlacedByYou } from './icons'
import { SettingsButton } from './SettingsButton'
import { blocksOn, dayProgress, dayTitle, NOT_YET, rowState, rowSub, sessionsAhead, todayIn, type RowState } from './today'
import { addDays, mondayOf, time12, today, toLocal, weekdayShort, type DateString } from './time'

type Loaded = { for: DateString } & ({ status: 'ready'; week: Week } | { status: 'error'; message: string })

const WAITING = 'Accept or Discard the new plan on the Week page first'

/**
 * The Today view (Milestone 10, web/DESIGN.md "Today view"): today's blocks in time order, a daily bar,
 * and a circle on each open session that marks it done, which is a check-in Yes. It loads this week
 * itself, so it shows today whichever week the Week page is on.
 */
export function TodayPage({
  checkIns,
  reload,
  active = true,
  onSaved,
  onShowWeek,
  onSettings,
}: {
  checkIns: CheckIn[]
  reload: number // bumped when the server changed something on its own, so the week loads again
  active?: boolean // shown (the phone's pager keeps it mounted off screen); coming back loads the week again
  onSaved: () => void // a change was saved: check-ins may have changed
  onShowWeek: () => void
  onSettings: () => void // the phone layout's gear
}) {
  const weekStart = mondayOf(today())
  const [loaded, setLoaded] = useState<Loaded>()
  const [now, setNow] = useState(() => new Date().toISOString())
  const [marking, setMarking] = useState<Set<string>>(new Set())
  const [problem, setProblem] = useState<{ title: string; body: string } | null>(null)
  const [checkingIn, setCheckingIn] = useState<CheckInTarget | null>(null)
  // Next week too, for Coming up (Part B); bumping `ahead` loads it again after a check-off.
  const nextStart = addDays(weekStart, 7)
  const [nextWeek, setNextWeek] = useState<Week | null>(null)
  const [ahead, setAhead] = useState(0)

  useEffect(() => {
    let current = true
    loadWeek(nextStart)
      .then((week) => current && setNextWeek(week))
      .catch(() => current && setNextWeek(null)) // Coming up just shows this week's
    return () => {
      current = false
    }
  }, [nextStart, reload, active, ahead])

  // The clock moves on, so a fixed event's circle opens once it starts.
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date().toISOString()), 60_000)
    return () => window.clearInterval(id)
  }, [])

  useEffect(() => {
    let current = true
    loadWeek(weekStart)
      .then((week) => current && setLoaded({ for: weekStart, status: 'ready', week }))
      .catch((error: unknown) => {
        const message = error instanceof WeekError ? error.message : 'Start it with uv run mycal-api in solver/.'
        if (current) setLoaded({ for: weekStart, status: 'error', message })
      })
    return () => {
      current = false
    }
  }, [weekStart, reload, active])

  const inMemory = peekWeek(weekStart)
  const week = inMemory ?? (loaded?.for === weekStart && loaded.status === 'ready' ? loaded.week : null)
  const failed = !week && loaded?.for === weekStart && loaded.status === 'error' ? loaded.message : null
  const date = week ? todayIn(week.timezone, now) : today()
  const blocks = week ? blocksOn(week.blocks, date, week.timezone) : []
  const progress = dayProgress(blocks)
  const blocked = week?.proposal ? WAITING : null
  const coming = week ? sessionsAhead([...week.blocks, ...(nextWeek?.blocks ?? [])], date, week.timezone) : []

  function saved(next: Week) {
    setLoaded({ for: weekStart, status: 'ready', week: next })
    setAhead((n) => n + 1) // a check-off can change next week too
    onSaved()
  }

  async function markDone(block: Block) {
    setMarking((ids) => new Set(ids).add(block.id))
    setProblem(null)
    try {
      saved(await answerCheckIn(block.id, { answer: 'yes' }, weekStart))
    } catch (error) {
      setProblem({
        title: `Couldn't mark ${block.title} done`,
        body: error instanceof WeekError ? error.message : "Can't reach the planner.",
      })
    } finally {
      setMarking((ids) => {
        const rest = new Set(ids)
        rest.delete(block.id)
        return rest
      })
    }
  }

  return (
    <main className="content">
      <div className="title-row">
        <div className="title-block">
          <span className="eyebrow">Today</span>
          <h1 className="page-title">{dayTitle(date)}</h1>
        </div>
        <SettingsButton onClick={onSettings} />
      </div>

      <div className="today-column">
        {failed && (
          <div className="banner" role="status">
            <div>
              <p className="banner-title">Today couldn't be loaded</p>
              <p className="banner-body">{failed}</p>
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
        {week?.proposal && (
          <div className="banner waiting-banner" role="status">
            <div>
              <p className="banner-title">A new plan is waiting</p>
              <p className="banner-body">Accept or discard it on the Week page before checking things off.</p>
            </div>
            <button type="button" className="secondary-button" onClick={onShowWeek}>
              Go to Week
            </button>
          </div>
        )}
        {!week && !failed && <p className="loading">Loading...</p>}

        {week && (
          <>
            <section className="progress-card" aria-label="Today's progress">
              <span className="progress-label">{progress.label}</span>
              {progress.total > 0 && (
                <div
                  className="progress-track"
                  role="progressbar"
                  aria-label="Sessions done today"
                  aria-valuemin={0}
                  aria-valuemax={progress.total}
                  aria-valuenow={progress.done}
                >
                  <div className="progress-fill" style={{ width: `${progress.percent}%` }} />
                </div>
              )}
            </section>

            <CheckInBanner checkIns={checkIns} timezone={week.timezone} blocked={blocked} onCheckIn={setCheckingIn} />

            <section aria-labelledby="schedule-label">
              <h2 id="schedule-label" className="section-label">
                Schedule
              </h2>
              {blocks.length === 0 ? (
                <ul className="list-card">
                  <li className="empty-row">Nothing planned today.</li>
                </ul>
              ) : (
                <ol className="today-list">
                  {blocks.map((block) => (
                    <TodayRow
                      key={block.id}
                      block={block}
                      timezone={week.timezone}
                      state={rowState(block, now)}
                      busy={marking.has(block.id)}
                      blocked={blocked}
                      now={now}
                      onDone={() => markDone(block)}
                      onChange={() => setCheckingIn(targetFromBlock(block))}
                    />
                  ))}
                </ol>
              )}
            </section>

            {coming.length > 0 && (
              <section aria-labelledby="coming-label">
                <h2 id="coming-label" className="section-label">
                  Coming up
                </h2>
                <ol className="today-list">
                  {coming.map((block) => (
                    <AheadRow
                      key={block.id}
                      block={block}
                      timezone={week.timezone}
                      busy={marking.has(block.id)}
                      blocked={blocked}
                      onDone={() => markDone(block)}
                    />
                  ))}
                </ol>
              </section>
            )}
          </>
        )}
      </div>

      {checkingIn && week && (
        <CheckInDialog
          key={checkingIn.block_id}
          target={checkingIn}
          timezone={week.timezone}
          weekStart={weekStart}
          frames={week.frames}
          slotMin={week.slot_min}
          backLabel="Today"
          onClose={() => setCheckingIn(null)}
          onSaved={saved}
        />
      )}
    </main>
  )
}

function TodayRow({
  block,
  timezone,
  state,
  busy,
  blocked,
  now,
  onDone,
  onChange,
}: {
  block: Block
  timezone: string
  state: RowState
  now: string // UTC ISO
  busy: boolean
  blocked: string | null
  onDone: () => void
  onChange: () => void // open the check-in for this block (or change its answer)
}) {
  const start = toLocal(block.start, timezone).minutes
  const end = toLocal(block.end, timezone).minutes
  const finished = state === 'done' || state === 'partial'
  const kind = finished ? 'done' : state === 'missed' ? 'missed' : block.fixed ? 'fixed' : 'placed'
  // Tapping anywhere on the card opens the check-in (or Change answer): once it has started, as in the Week popover.
  const opens = state !== 'none' && state !== 'notYet' && canCheckIn(block, now)
  return (
    <li className="today-row">
      <div className="today-time">
        <span className="today-start">{time12(start)}</span>
        <span className="today-end">{time12(end)}</span>
      </div>
      <div className={`today-block ${kind}`}>
        {opens && (
          <button
            type="button"
            className="card-hit"
            // An answered card's circle already says Change answer, so this one stays out of the tab order.
            aria-label={state === 'open' ? `Check in ${block.title}` : undefined}
            aria-hidden={state === 'open' ? undefined : true}
            tabIndex={state === 'open' ? undefined : -1}
            title={blocked ?? undefined}
            disabled={blocked !== null}
            onClick={onChange}
          />
        )}
        <div className="row-text">
          <span className="today-title">{block.title}</span>
          <span className="today-sub">{rowSub(block)}</span>
        </div>
        {/* Moved by hand: the planner leaves it where it is (Unlock on the Week page hands it back). */}
        {block.locked && kind === 'placed' && <PlacedByYou />}
        {state === 'open' || state === 'notYet' ? (
          <button
            type="button"
            className="check-circle"
            aria-label={`Mark ${block.title} done`}
            title={state === 'notYet' ? NOT_YET : (blocked ?? undefined)}
            disabled={state === 'notYet' || busy || blocked !== null}
            onClick={onDone}
          >
            <span className="check-ring" aria-hidden="true" />
          </button>
        ) : state !== 'none' ? (
          <button
            type="button"
            className="check-circle"
            aria-label={`Change answer for ${block.title}`}
            title={blocked ?? 'Change answer'}
            disabled={blocked !== null}
            onClick={onChange}
          >
            {state === 'missed' ? <span className="check-missed" aria-hidden="true" /> : <Check />}
          </button>
        ) : null}
      </div>
    </li>
  )
}

/** A session on a later day that can be checked off now (Part B): its day and start, then as on Today. */
function AheadRow({
  block,
  timezone,
  busy,
  blocked,
  onDone,
}: {
  block: Block
  timezone: string
  busy: boolean
  blocked: string | null
  onDone: () => void
}) {
  const start = toLocal(block.start, timezone)
  return (
    <li className="today-row">
      <div className="today-time">
        <span className="today-start">{weekdayShort(start.date)}</span>
        <span className="today-end">{time12(start.minutes)}</span>
      </div>
      <div className="today-block placed">
        <div className="row-text">
          <span className="today-title">{block.title}</span>
          <span className="today-sub">{rowSub(block)}</span>
        </div>
        {block.locked && <PlacedByYou />}
        <button
          type="button"
          className="check-circle"
          aria-label={`Mark ${block.title} done`}
          title={blocked ?? 'Done already: mark it done now'}
          disabled={busy || blocked !== null}
          onClick={onDone}
        >
          <span className="check-ring" aria-hidden="true" />
        </button>
      </div>
    </li>
  )
}

function Check() {
  return (
    <span className="check-done" aria-hidden="true">
      <svg width="14" height="14" viewBox="0 0 24 24">
        <path d="M5 12l4 4 10-10" fill="none" stroke="var(--accent-contrast)" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </span>
  )
}
