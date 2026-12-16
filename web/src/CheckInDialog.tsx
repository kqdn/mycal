import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { answerCheckIn, previewCheckIn, WeekError, type CheckInPreview, type Week } from './api'
import {
  ACTION_LABELS,
  ANSWERS,
  answerHint,
  answerQuestion,
  asksAction,
  canFinishSubtask,
  checkInRequest,
  confirmLabel,
  emptyCheckIn,
  graceLine,
  lengthMin,
  missTile,
  previewRequest,
  updateCheckIn,
  validateCheckIn,
  type CheckInErrors,
  type CheckInForm,
  type CheckInTarget,
  type MissTile,
} from './checkIn'
import type { CatchUpDraft } from './draft'
import { FieldError } from './fields'
import { BackIcon } from './icons'
import { DurationPicker } from './TimePicker'
import { usePhone } from './usePhone'
import { whenLine } from './itemDetails'
import { formFrom, missHint, type DayContext, type ItemRequest } from './itemForm'
import { NewItemDialog } from './NewItemDialog'
import { checkInProposes } from './proposal'
import { estimateLabel, today, type DateString } from './time'

interface Props {
  target: CheckInTarget
  timezone: string
  weekStart: DateString // the viewed week, which the answer returns
  frames: DayContext['frames'] // for the catch-up item dialog
  slotMin: number
  backLabel: string // the phone layout's back link: the page it was opened from ("Today", "Week")
  // The answer (and a changed catch-up item) as it was when its save came back as a new plan,
  // reopened by Back to edit.
  draft?: CheckInDraft
  onClose: () => void
  onSaved: (week: Week, draft: CheckInDraft) => void // with what was sent, for Back to edit
}

export interface CheckInDraft {
  form: CheckInForm
  catchUp: CatchUpDraft | null
}

/**
 * The check-in dialog (web/DESIGN.md, "Check-ins"): Yes, Partly or No for one
 * session, and what happens to the time missed. Mounted while open.
 */
export function CheckInDialog({ target, timezone, weekStart, frames, slotMin, backLabel, draft, onClose, onSaved }: Props) {
  const phone = usePhone() // the phone layout: a full screen with answer cards (web/DESIGN.md, "Phone layout")
  const dialog = useRef<HTMLDialogElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const [form, setForm] = useState<CheckInForm>(() => draft?.form ?? emptyCheckIn(target))
  const [showErrors, setShowErrors] = useState(false)
  const [saving, setSaving] = useState(false)
  const [serverError, setServerError] = useState<string | null>(null)
  // A 409 asks to accept fewer sessions; the next Save sends that acceptance.
  const [question, setQuestion] = useState<string | null>(null)
  const errors: CheckInErrors = showErrors ? validateCheckIn(form, target) : {}
  const answered = target.status !== 'planned'
  const [openedAt] = useState(() => new Date().toISOString())
  // What the answer would do to the missed time, worked out by the server as the form changes.
  // Kept with the request it answers, so one for an earlier choice is never shown.
  const [previewed, setPreviewed] = useState<{ key: string; preview: CheckInPreview | null; error: string | null }>({
    key: '',
    preview: null,
    error: null,
  })
  const [editingCatchUp, setEditingCatchUp] = useState(Boolean(draft?.catchUp))
  // A catch-up item changed before Back to edit: its dialog reopens on top, as it was.
  const [catchUpDraft, setCatchUpDraft] = useState<CatchUpDraft | null>(draft?.catchUp ?? null)
  const asked = previewRequest(form, target)
  const askedKey = asked === null ? '' : JSON.stringify(asked)
  const preview = previewed.key === askedKey ? previewed.preview : null
  const previewError = previewed.key === askedKey ? previewed.error : null

  useEffect(() => {
    if (askedKey === '') return
    let current = true
    // A short wait, so typing "1h 15m" asks once.
    const timer = window.setTimeout(() => {
      previewCheckIn(target.block_id, JSON.parse(askedKey))
        .then((shown) => {
          if (current) setPreviewed({ key: askedKey, preview: shown, error: null })
        })
        .catch((error: unknown) => {
          const message = error instanceof WeekError ? error.message : null
          if (current) setPreviewed({ key: askedKey, preview: null, error: message })
        })
    }, 250)
    return () => {
      current = false
      window.clearTimeout(timer)
    }
  }, [askedKey, target.block_id])

  // A layout effect runs before the catch-up dialog's own (plain) effect, so after Back to edit
  // this one opens first and the catch-up one opens on top of it.
  useLayoutEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    element?.querySelector<HTMLElement>('[role="radio"]')?.focus()
  }, [])

  // The phone's full screen sits between two see-through gaps in a native horizontal scroller, so a swipe
  // either way scrolls it off (run by iOS at the screen's full rate), showing the page under it. It starts
  // on the screen; reaching a gap closes it, like the back link.
  useLayoutEffect(() => {
    const element = dialog.current
    if (!phone || !element) return
    element.scrollTo({ left: element.clientWidth, behavior: 'instant' })
    const onScroll = () => {
      const width = element.clientWidth
      if (width > 0 && (element.scrollLeft <= 1 || element.scrollLeft >= 2 * width - 1)) element.close()
    }
    element.addEventListener('scroll', onScroll, { passive: true })
    return () => element.removeEventListener('scroll', onScroll)
  }, [phone])

  useEffect(() => {
    if ((serverError || question) && body.current) body.current.scrollTop = 0
  }, [serverError, question])

  function update(changes: Partial<CheckInForm>) {
    setForm((current) => updateCheckIn(current, changes))
    setQuestion(null) // a different answer may not lose a session
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (saving) return
    if (Object.keys(validateCheckIn(form, target)).length > 0) {
      setShowErrors(true)
      return
    }
    setSaving(true)
    setServerError(null)
    try {
      const request = checkInRequest(form, question !== null)
      const week = await answerCheckIn(target.block_id, { ...request, propose: checkInProposes(request, target.on_miss) }, weekStart)
      onSaved(week, { form, catchUp: null })
      dialog.current?.close()
    } catch (error) {
      if (error instanceof WeekError && error.kind === 'confirm') setQuestion(error.message)
      else setServerError(error instanceof WeekError ? error.message : "Can't reach the planner. Is uv run mycal-api running?")
      setSaving(false)
    }
  }

  // "Finished the whole subtask" (Part B): Yes for this session, and its subtask done, with its sessions
  // ahead removed. A check-off, saved with no re-plan; the page shows its Undo bar.
  async function finish() {
    if (saving) return
    setSaving(true)
    setServerError(null)
    try {
      const week = await answerCheckIn(target.block_id, { answer: 'yes', finish: true }, weekStart)
      onSaved(week, { form, catchUp: null })
      dialog.current?.close()
    } catch (error) {
      setServerError(error instanceof WeekError ? error.message : "Can't reach the planner. Is uv run mycal-api running?")
      setSaving(false)
    }
  }

  function saveCatchUp(request: ItemRequest): Promise<Week> {
    // A changed catch-up item always moves work, so it is always a proposal.
    return answerCheckIn(target.block_id, { ...checkInRequest(form, question !== null), catch_up: request, propose: true }, weekStart)
  }

  // The catch-up item's dialog starts from the draft, or from what the server would add.
  const catchUp: CatchUpDraft | null =
    catchUpDraft ??
    (preview?.catch_up ? { form: formFrom(preview.catch_up, today()), weekStart: preview.catch_up.week_start } : null)

  const length = lengthMin(target)
  const tile = preview === null ? null : missTile(preview, slotMin)
  const grace = graceLine(target, timezone, openedAt)
  const close = () => dialog.current?.close()
  const finishButton = canFinishSubtask(target) && (
    <button type="button" className="secondary-button check-in-finish" onClick={() => void finish()}>
      Finished the whole subtask
    </button>
  )

  // The fields after the answer. Desktop shows them under the answers; the phone, inside the picked card.
  const doneField = form.answer === 'partly' && (
    <div className="field">
      <label htmlFor="check-in-done" className="field-label">
        How much did you get done?
      </label>
      <DurationPicker
        id="check-in-done"
        invalid={errors.done !== undefined}
        describedBy={errors.done ? 'done-error' : undefined}
        step={slotMin}
        maxHours={24}
        value={form.done}
        onChange={(done) => update({ done })}
      />
      <FieldError field="done" message={errors.done} />
    </div>
  )
  const actionField = asksAction(form) && (
    <div className="field">
      <span className="field-label" id="action-label">
        {form.answer === 'partly' ? 'The rest' : 'The time you missed'}
      </span>
      <div className="segmented" role="radiogroup" aria-labelledby="action-label">
        {target.choices.map((value) => (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={form.action === value}
            className={form.action === value ? 'segment selected' : 'segment'}
            onClick={() => update({ action: value })}
          >
            {ACTION_LABELS[value]}
          </button>
        ))}
      </div>
      <FieldError field="action" message={errors.action} />
      {form.action !== null && tile === null && <p className="hint">{missHint(form.action)}</p>}
    </div>
  )
  const missed = asksAction(form) && (
    <>
      {tile && <MissTileView tile={tile} onEdit={preview?.catch_up ? () => setEditingCatchUp(true) : undefined} />}
      {previewError && <p className="field-error">{previewError}</p>}
    </>
  )
  const banners = (
    <>
      {question && (
        <div className="banner" role="alert">
          <p className="banner-title">Fewer sessions</p>
          <p className="banner-body">{question} Save anyway to accept it.</p>
        </div>
      )}
      {serverError && (
        <div className="banner" role="alert">
          <p className="banner-title">Couldn't save it</p>
          <p className="banner-body">{serverError}</p>
        </div>
      )}
    </>
  )

  return (
    <dialog
      ref={dialog}
      // While saving, or with the catch-up item's dialog on top, the screen doesn't swipe away.
      className={phone && (saving || editingCatchUp) ? 'item-dialog check-in-dialog holding' : 'item-dialog check-in-dialog'}
      aria-labelledby="check-in-title"
      onClose={onClose}
      onCancel={(event) => saving && event.preventDefault()}
    >
      {phone && <div className="check-in-gap" aria-hidden="true" />}
      {phone ? (
        <form onSubmit={submit} className="check-in-screen">
          <div className="dialog-body" ref={body}>
            <fieldset className="dialog-fields" disabled={saving}>
              <header className="check-in-screen-head">
                <button type="button" className="back-link" onClick={close}>
                  <BackIcon />
                  {backLabel}
                </button>
                <span className="eyebrow">{answered ? 'Change answer' : 'Check in'}</span>
                <h2 id="check-in-title" className="check-in-screen-title">
                  {target.title}
                </h2>
                <p className="check-in-screen-when">
                  {whenLine(target, timezone)} · {estimateLabel(length)}
                </p>
              </header>
              {banners}

              <div className="field">
                <h3 className="check-in-question" id="answer-label">
                  {answerQuestion(target)}
                </h3>
                <div className="answer-cards" role="radiogroup" aria-labelledby="answer-label" data-field="answer">
                  {ANSWERS.map(({ value, label }) => {
                    const picked = form.answer === value
                    return (
                      <div key={value} className={picked ? 'answer-card selected' : 'answer-card'}>
                        <button type="button" role="radio" aria-checked={picked} className="answer-card-pick" onClick={() => update({ answer: value })}>
                          <span className="answer-radio" aria-hidden="true" />
                          <span className="answer-card-text">
                            <span className="answer-card-label">{label}</span>
                            <span className="answer-card-hint">{answerHint(value)}</span>
                          </span>
                        </button>
                        {picked && asksAction(form) && (
                          <div className="answer-card-fields">
                            {doneField}
                            {actionField}
                            {missed}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
                <FieldError field="answer" message={errors.answer} />
              </div>

              <button type="submit" className="primary-button check-in-confirm">
                {saving ? 'Saving...' : confirmLabel(form, question !== null)}
              </button>
              {finishButton}
              {grace && <p className="hint check-in-grace">{grace}</p>}
            </fieldset>
          </div>
        </form>
      ) : (
      <form onSubmit={submit}>
        <header className="dialog-header">
          <button type="button" className="text-button" onClick={close} disabled={saving}>
            Cancel
          </button>
          <h2 id="check-in-title" className="dialog-title">
            {answered ? 'Change answer' : 'Check in'}
          </h2>
          <button type="submit" className="primary-button" disabled={saving}>
            {saving ? 'Saving...' : question ? 'Save anyway' : 'Save'}
          </button>
        </header>

        <div className="dialog-body" ref={body}>
          <fieldset className="dialog-fields" disabled={saving}>
            {banners}

            <div className="check-in-session">
              <span className="row-title">{target.title}</span>
              <span className="row-sub">
                {whenLine(target, timezone)} · {estimateLabel(length)}
              </span>
            </div>

            <div className="field">
              <span className="field-label" id="answer-label">
                {answerQuestion(target)}
              </span>
              <div className="segmented" role="radiogroup" aria-labelledby="answer-label" data-field="answer">
                {ANSWERS.map(({ value, label }) => (
                  <button
                    key={value}
                    type="button"
                    role="radio"
                    aria-checked={form.answer === value}
                    className={form.answer === value ? 'segment selected' : 'segment'}
                    onClick={() => update({ answer: value })}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <FieldError field="answer" message={errors.answer} />
              {!errors.answer && form.answer !== null && <p className="hint">{answerHint(form.answer)}</p>}
            </div>

            {doneField}
            {actionField}
            {missed}

            {finishButton}
            {grace && <p className="hint check-in-grace">{grace}</p>}
          </fieldset>
        </div>
      </form>
      )}
      {phone && <div className="check-in-gap" aria-hidden="true" />}

      {editingCatchUp && catchUp && (
        <NewItemDialog
          weekStart={weekStart}
          timezone={timezone}
          frames={frames}
          slotMin={slotMin}
          catchUp={{ ...catchUp, save: saveCatchUp }}
          onClose={() => {
            setEditingCatchUp(false)
            setCatchUpDraft(null)
          }}
          onSaved={(week, itemForm) => {
            onSaved(week, { form, catchUp: { form: itemForm, weekStart: catchUp.weekStart } })
            dialog.current?.close()
          }}
        />
      )}
    </dialog>
  )
}

/** The tile under the choice (web/DESIGN.md, "Check-ins"): what happens to the missed time. A catch-up opens its item dialog. */
function MissTileView({ tile, onEdit }: { tile: MissTile; onEdit?: () => void }) {
  const body = (
    <>
      <span className="miss-tile-label">
        {tile.label}
        {onEdit && <span className="miss-tile-edit">Edit</span>}
      </span>
      <span className="miss-tile-title">{tile.title}</span>
      {tile.text && <span className="miss-tile-text">{tile.text}</span>}
      {tile.rows.map(([label, value]) => (
        <span key={label} className="miss-tile-row">
          <span className="miss-tile-key">{label}</span>
          <span>{value}</span>
        </span>
      ))}
    </>
  )
  return onEdit ? (
    <button type="button" className="miss-tile" onClick={onEdit} aria-label={`${tile.label}: ${tile.title}. Edit it`}>
      {body}
    </button>
  ) : (
    <div className="miss-tile">{body}</div>
  )
}
