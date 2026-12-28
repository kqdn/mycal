import { useEffect, useRef, useState } from 'react'
import { AccountSection, type Account } from './AccountSection'
import { listFrames, listRules, loadWeek, WeekError } from './api'
import { FrameDialog } from './FrameDialog'
import { BackIcon } from './icons'
import { NotificationsSection } from './NotificationsSection'
import type { Notifications } from './useNotifications'
import type { Draft } from './draft'
import { frameDetail, frameLabel, type FrameForm, type FrameOut } from './frameForm'
import { RuleDialog } from './RuleDialog'
import { ruleDetail, ruleFormFrom, ruleLabel, ruleSentence, sortRules, type RuleForm, type RuleOut } from './ruleForm'
import type { DateString } from './time'
import { useShortcuts } from './useShortcuts'

interface Props {
  week: DateString // the week last viewed; changes return it and the Week tab shows it
  backLabel: string // the page Settings was opened from, which the phone layout's back link names
  onBack: () => void // that back link
  // A change was made as a proposal: show it on the Week tab, with the form for Back to edit (null after a delete).
  onChanged: (draft: Draft | null) => void
  resume?: Draft | null // Back to edit: open this frame or rule dialog as it was
  onResumed?: () => void // the resumed dialog is open, so it isn't opened again
  account: Account // the Account group, after Frames and rules
  notifications: Notifications // the Notifications group, after Account
}

type Load<T> = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; rows: T[] }
type Focus = { section: 'frame' | 'rule'; ids: Set<string>; edited?: string; deleted: boolean }

/** The Settings page (web/DESIGN.md, "Settings"): Frames and rules, then Account, then Notifications. */
export function RulesPage({ week, backLabel, onBack, onChanged, resume, onResumed, account, notifications }: Props) {
  const [frames, setFrames] = useState<Load<FrameOut>>({ status: 'loading' })
  const [rules, setRules] = useState<Load<RuleOut>>({ status: 'loading' })
  const [reload, setReload] = useState(0)
  // The planner's slot size, for "Planned as" under a daily limit. From the week, never hardcoded.
  const [slotMin, setSlotMin] = useState<number | null>(null)
  // The open dialog: closed, or adding or editing a frame or a rule.
  const [frameDialog, setFrameDialog] = useState<{ editing?: FrameOut; draft?: FrameForm } | null>(() =>
    resume?.kind === 'frame' ? { editing: resume.editing, draft: resume.form } : null,
  )
  const [ruleDialog, setRuleDialog] = useState<{ editing?: RuleOut; draft?: RuleForm } | null>(() =>
    resume?.kind === 'rule' ? { editing: resume.editing, draft: resume.form } : null,
  )
  // Where focus goes once the lists have reloaded: a saved row, or the section's add button after a delete.
  const focusAfter = useRef<Focus | null>(null)

  useEffect(() => {
    if (resume) onResumed?.()
  }, [resume, onResumed])

  useEffect(() => {
    let current = true
    const failed = (error: unknown) => ({
      status: 'error' as const,
      message: error instanceof WeekError ? error.message : "Can't reach the planner.",
    })
    listFrames()
      .then((rows) => current && setFrames({ status: 'ready', rows }))
      .catch((error: unknown) => current && setFrames(failed(error)))
    listRules()
      .then((rows) => current && setRules({ status: 'ready', rows: sortRules(rows) }))
      .catch((error: unknown) => current && setRules(failed(error)))
    return () => {
      current = false
    }
  }, [reload])

  useEffect(() => {
    loadWeek(week)
      .then((loaded) => setSlotMin(loaded.slot_min))
      .catch(() => setSlotMin(null))
  }, [week])

  // After a save, focus the saved row (the new one when adding); after a delete, the add button.
  useEffect(() => {
    const target = focusAfter.current
    if (!target) return
    const list = target.section === 'frame' ? frames : rules
    if (list.status !== 'ready') return
    focusAfter.current = null
    if (target.deleted) {
      document.getElementById(`add-${target.section}`)?.focus()
      return
    }
    const id = target.edited ?? list.rows.find((row) => !target.ids.has(row.id))?.id
    if (id) document.querySelector<HTMLElement>(`[data-${target.section}="${id}"]`)?.focus()
  }, [frames, rules])

  function saved(section: 'frame' | 'rule', editing: { id: string } | undefined, draft: Draft | null, deleted: boolean) {
    const list = section === 'frame' ? frames : rules
    const ids = new Set(list.status === 'ready' ? list.rows.map((row) => row.id) : [])
    focusAfter.current = { section, ids, edited: editing?.id, deleted }
    setReload((n) => n + 1)
    onChanged(draft)
  }

  const loadError = frames.status === 'error' ? frames.message : rules.status === 'error' ? rules.message : null

  // F and R add a frame or a rule, like the sections' add buttons.
  useShortcuts('settings', (action) => {
    if (action.type === 'newFrame' && frames.status === 'ready') {
      setFrameDialog({})
      return true
    }
    if (action.type === 'newRule' && rules.status === 'ready') {
      setRuleDialog({})
      return true
    }
    return false
  })

  return (
    <main className="content">
      <div className="title-row">
        <div className="title-block">
          <span className="eyebrow desktop-only">Your planner</span>
          {/* Phones reach this page from a page's gear button, so they get a way back to it. */}
          <button type="button" className="back-link phone-only" onClick={onBack}>
            <BackIcon />
            {backLabel}
          </button>
          <h1 className="page-title">Settings</h1>
        </div>
      </div>

      {loadError && (
        <div className="banner" role="status">
          <div>
            <p className="banner-title">Couldn't load frames and rules</p>
            <p className="banner-body">{loadError}</p>
          </div>
        </div>
      )}

      <div className="rules-column">
        <h2 className="settings-heading">Frames and rules</h2>
        <section aria-labelledby="frames-label">
          <SectionHeader
            id="frames-label"
            label="Work frames"
            description="Times when flexible work may be placed, every week."
            addId="add-frame"
            addLabel="Add frame"
            disabled={frames.status !== 'ready'}
            onAdd={() => setFrameDialog({})}
          />
          <div className="list-card">
            {frames.status === 'loading' && <p className="empty-row">Loading...</p>}
            {frames.status === 'ready' && frames.rows.length === 0 && (
              <p className="empty-row">No work frames. Items without their own times can't be placed until you add one.</p>
            )}
            {frames.status === 'ready' &&
              frames.rows.map((frame) => (
                <button
                  key={frame.id}
                  type="button"
                  className="edit-row"
                  data-frame={frame.id}
                  aria-label={frameLabel(frame)}
                  onClick={() => setFrameDialog({ editing: frame })}
                >
                  <span className="row-text">
                    <span className="row-title">{frame.name}</span>
                    <span className="row-sub">{frameDetail(frame)}</span>
                  </span>
                  <RowChevron />
                </button>
              ))}
          </div>
        </section>

        <section aria-labelledby="rules-label">
          <SectionHeader
            id="rules-label"
            label="Rules"
            description="Limits and wishes the planner follows when it places work."
            addId="add-rule"
            addLabel="Add rule"
            disabled={rules.status !== 'ready'}
            onAdd={() => setRuleDialog({})}
          />
          <div className="list-card">
            {rules.status === 'loading' && <p className="empty-row">Loading...</p>}
            {rules.status === 'ready' && rules.rows.length === 0 && (
              <p className="empty-row">No rules yet. The planner only uses your work frames and each item's times.</p>
            )}
            {rules.status === 'ready' &&
              rules.rows.map((rule) => (
                <button
                  key={rule.id}
                  type="button"
                  className="edit-row"
                  data-rule={rule.id}
                  aria-label={ruleLabel(rule)}
                  onClick={() => setRuleDialog({ editing: rule })}
                >
                  <span className="row-text">
                    <span className="row-title">{ruleSentence(ruleFormFrom(rule))}</span>
                    <span className="row-sub">{ruleDetail(rule)}</span>
                  </span>
                  <RowChevron />
                </button>
              ))}
          </div>
        </section>

        <AccountSection account={account} />
        <NotificationsSection notifications={notifications} />
      </div>

      {frameDialog && (
        <FrameDialog
          key={frameDialog.editing?.id ?? 'new'}
          week={week}
          slotMin={slotMin}
          editing={frameDialog.editing}
          draft={frameDialog.draft}
          onClose={() => setFrameDialog(null)}
          onSaved={(form, w) => saved('frame', frameDialog.editing, w.proposal ? { kind: 'frame', editing: frameDialog.editing, form } : null, false)}
          onDeleted={() => saved('frame', frameDialog.editing, null, true)}
        />
      )}

      {ruleDialog && (
        <RuleDialog
          key={ruleDialog.editing?.id ?? 'new'}
          week={week}
          slotMin={slotMin}
          editing={ruleDialog.editing}
          draft={ruleDialog.draft}
          onClose={() => setRuleDialog(null)}
          onSaved={(form, w) => saved('rule', ruleDialog.editing, w.proposal ? { kind: 'rule', editing: ruleDialog.editing, form } : null, false)}
          onDeleted={() => saved('rule', ruleDialog.editing, null, true)}
        />
      )}
    </main>
  )
}

interface HeaderProps {
  id: string
  label: string
  description: string
  addId: string
  addLabel: string
  disabled: boolean
  onAdd: () => void
}

function SectionHeader({ id, label, description, addId, addLabel, disabled, onAdd }: HeaderProps) {
  return (
    <div className="section-header">
      <div className="section-text">
        <h3 id={id} className="section-label">
          {label}
        </h3>
        <p className="section-description">{description}</p>
      </div>
      <button id={addId} type="button" className="secondary-button add-button" disabled={disabled} onClick={onAdd}>
        <Plus />
        {addLabel}
      </button>
    </div>
  )
}

function Plus() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path d="M9 3.5v11M3.5 9h11" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

function RowChevron() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true" className="row-chevron">
      <path d="M7 4l5 5-5 5" fill="none" stroke="var(--text-muted)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}
