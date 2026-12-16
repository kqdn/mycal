import { useCallback, useEffect, useRef, useState } from 'react'
import {
  acceptProposal,
  answerCheckIn,
  clearWeekCache,
  deleteBlock,
  deleteItem,
  deleteSeries,
  discardProposal,
  getItem,
  getSeries,
  listCheckIns,
  loadWeek,
  extendBlock,
  moveBlock,
  onCheckOff,
  peekWeek,
  pullIn,
  splitSeries,
  uncheckBlock,
  undoLast,
  unlockBlock,
  updateItem,
  WeekError,
  type Block,
  type CheckIn,
  type CheckOff,
  type Week,
} from './api'
import { CheckOffBar } from './CheckOffBar'
import type { Account } from './AccountSection'
import { BottomBar } from './BottomBar'
import { CheckInBanner } from './CheckInBanner'
import { newAction, viewFromParam, type BarTab } from './nav'
import { SettingsButton } from './SettingsButton'
import { SettingsSwipe } from './SettingsSwipe'
import { isPagerView } from './swipe'
import { Pager } from './Pager'
import { matchesMedia, PHONE_QUERY, usePhone } from './usePhone'
import { NotificationsBanner } from './NotificationsBanner'
import { closeSettledNotifications } from './push'
import {
  CHECK_IN_LINK_EVENT,
  linkOutcome,
  readCheckInLink,
  takeRememberedCheckInLink,
  takeTappedCheckInLink,
  type CheckInLink,
} from './checkInLink'
import { useNotifications } from './useNotifications'
import { CheckInDialog } from './CheckInDialog'
import { movedEvent, movedSeries } from './drag'
import { pendingKey, targetFromBlock, type CheckInTarget } from './checkIn'
import { weekAfterDelete } from './itemDetails'
import { formAt, formFrom, toRequest, type ItemForm } from './itemForm'
import { ItemPopover, type DeleteScope, type PopoverTarget, type Scope } from './ItemPopover'
import { NewItemDialog } from './NewItemDialog'
import { changedBlocks, otherSpot, proposalChanges, shownWeek, weekWithChanges } from './proposal'
import { ProposalBar } from './ProposalBar'
import { ChangesCard, CompareControls } from './ProposalBanner'
import { MoveChoice } from './MoveChoice'
import { formFromSeries, toSeriesRequest } from './repeatForm'
import { ProjectsPage } from './ProjectsPage'
import { draftView, type Draft, type EditingItem } from './draft'
import { RulesPage } from './RulesPage'
import { TodayPage } from './TodayPage'
import { ShortcutsHelp } from './ShortcutsHelp'
import { scrollMinuteFor } from './layout'
import { addDays, estimateLabel, mondayOf, today, toLocal, weekTitle, type DateString } from './time'
import { HELP_ID, pointedBlock, toggleHelp, useShortcuts } from './useShortcuts'
import { WeekGrid, type Compare } from './WeekGrid'

type Problem = { title: string; body: string }
type Result = { status: 'error'; problem: Problem } | { status: 'ready'; week: Week }
type State = { status: 'loading' } | Result
type View = 'today' | 'week' | 'projects' | 'settings'

const PAGE_NAMES: Record<BarTab, string> = { today: 'Today', week: 'Week', projects: 'Projects' }

/** The week in the URL (?week=2026-11-16), or this week's Monday. */
function weekFromUrl(): DateString {
  const param = new URLSearchParams(window.location.search).get('week')
  return param && /^\d{4}-\d{2}-\d{2}$/.test(param) ? mondayOf(param) : mondayOf(today())
}

/** The page in the URL (see viewFromParam). */
function viewFromUrl(): View {
  return viewFromParam(new URLSearchParams(window.location.search).get('view'))
}

function urlFor(view: View, weekStart: DateString): string {
  return view === 'week' ? `?week=${weekStart}` : `?view=${view}&week=${weekStart}`
}

/**
 * Put a page or week in the address. On desktop it's a new history entry, for Back and Forward. In the phone
 * layout it replaces the current one: with history to go back to, iOS turns a swipe from the screen's left
 * edge into Back, with its own page animation, over the pager's swipe (web/DESIGN.md, "Phone layout").
 */
function setUrl(url: string): void {
  if (matchesMedia(PHONE_QUERY)) window.history.replaceState(null, '', url)
  else window.history.pushState(null, '', url)
}

export default function App({ account }: { account: Account }) {
  const notifications = useNotifications(account.userId)
  // A tapped check-in notification (checkInLink.ts): from the address, or kept across signing in.
  const [link, setLink] = useState<CheckInLink | null>(
    () => readCheckInLink(window.location.search) ?? takeRememberedCheckInLink(),
  )
  const [weekStart, setWeekStart] = useState(() => (link ? mondayOf(link.week) : weekFromUrl()))
  // The week just set, for the address: a handler that jumps weeks and then switches page (a new plan
  // from Projects opens on Week) would otherwise write the week from before the jump.
  const latestWeek = useRef(weekStart)
  latestWeek.current = weekStart
  const [view, setView] = useState<View>(() => (link ? 'week' : viewFromUrl()))
  const [info, setInfo] = useState<Problem | null>(null) // a neutral note, like "Already checked in"
  // The page Settings was opened from: its back link names it and the bottom bar lights it (Week when
  // Settings is opened from the address or the desktop tab).
  const [settingsFrom, setSettingsFrom] = useState<BarTab>('week')
  const phone = usePhone()
  // Each result remembers which week it is for; a newer week shows as loading.
  const [result, setResult] = useState<{ for: DateString } & Result>()
  const [adding, setAdding] = useState(false)
  const [addingProject, setAddingProject] = useState(false)
  // The New item form a click on an empty slot starts from (its day and time); null for an empty one.
  const [addStart, setAddStart] = useState<ItemForm | null>(null)
  const [reload, setReload] = useState(0) // bump to fetch the viewed week again
  // The item details popover, and deletes started from it. A delete keeps
  // running after the popover closes, so its state lives here.
  const [open, setOpen] = useState<PopoverTarget | null>(null)
  const [pending, setPending] = useState<Set<string>>(new Set())
  const [deleteErrors, setDeleteErrors] = useState<Record<string, string>>({})
  const [pageProblem, setPageProblem] = useState<Problem | null>(null)
  // A repeating fixed event was dropped: which dates move (Milestone 9).
  const [moveChoice, setMoveChoice] = useState<{
    block: Block
    anchor: DOMRect
    pick: (scope: 'one' | 'following') => void
    cancel: () => void
  } | null>(null)
  // Editing: the item being loaded for the dialog, why that failed, and the dialog's starting point.
  const [opening, setOpening] = useState<string | null>(null)
  const [openError, setOpenError] = useState<{ itemId: string; message: string } | null>(null)
  const [editing, setEditing] = useState<EditingItem | null>(null)
  // Back to edit: what the dialog held when its save came back as the waiting new plan (`draft`),
  // and, once that plan is dropped, the dialog to reopen with it (`resume`), cleared when it closes.
  const [draft, setDraft] = useState<Draft | null>(null)
  const [resume, setResume] = useState<Draft | null>(null)
  // Check-ins (Milestone 7): the pending list, refreshed every minute, and the one being answered.
  const [checkIns, setCheckIns] = useState<CheckIn[]>([])
  const [checkingIn, setCheckingIn] = useState<CheckInTarget | null>(null)
  // The compare view (Milestone 8). Each is kept with the proposal (by its summary) it was for, so a new
  // proposal starts on its own version of the week with no old error: Current plan picked, Accept or
  // Discard failing, and a notice dismissed (by the week response that carried it).
  const [currentFor, setCurrentFor] = useState<string | null>(null)
  const [answering, setAnswering] = useState<'accept' | 'discard' | null>(null)
  const [proposalError, setProposalError] = useState<{ for: string; message: string } | null>(null)
  const [dismissedNotice, setDismissedNotice] = useState<Week | null>(null)
  const [selectedChange, setSelectedChange] = useState<{ for: string; blockId: string } | null>(null)
  const [reveal, setReveal] = useState(0) // bumped by a change tile, so the grid scrolls to it
  const lastPending = useRef<string | null>(null)
  const refreshCheckIns = useCallback(() => {
    listCheckIns()
      .then((list) => {
        // The server turns old check-ins into unanswered ones, which can re-plan, so a change it made reloads the week.
        const key = pendingKey(list)
        if (lastPending.current !== null && lastPending.current !== key) {
          clearWeekCache()
          setReload((n) => n + 1)
        }
        lastPending.current = key
        setCheckIns(list)
        void closeSettledNotifications(new Set(list.map((c) => c.block_id)))
      })
      .catch(() => {}) // the week's own banner says when the planner can't be reached
  }, [])
  useEffect(() => {
    refreshCheckIns()
    const id = window.setInterval(refreshCheckIns, 60_000)
    // Coming to the front also asks, so notifications settled meanwhile close right away.
    const onShow = () => {
      if (document.visibilityState === 'visible') refreshCheckIns()
    }
    document.addEventListener('visibilitychange', onShow)
    return () => {
      window.clearInterval(id)
      document.removeEventListener('visibilitychange', onShow)
    }
  }, [refreshCheckIns])
  // What a finishing delete needs to know now, not when it started.
  const viewing = useRef(weekStart)
  const openItem = useRef<string | null>(null)
  useEffect(() => {
    viewing.current = weekStart
  }, [weekStart])
  useEffect(() => {
    openItem.current = open?.itemId ?? null
  }, [open])
  const closePopover = useCallback(() => setOpen(null), [])
  // The last check-off (Part B), from any page: its Undo toast and freed-time question. `key` starts a new bar each time.
  const [checkOff, setCheckOff] = useState<(CheckOff & { key: number }) | null>(null)
  const [checkOffBusy, setCheckOffBusy] = useState<'undo' | 'pull' | null>(null)
  const [checkOffError, setCheckOffError] = useState<string | null>(null)
  useEffect(
    () =>
      onCheckOff((done) => {
        setCheckOff((last) => ({ ...done, key: (last?.key ?? 0) + 1 }))
        setCheckOffError(null)
      }),
    [],
  )
  const closeCheckOff = useCallback(() => {
    setCheckOff(null)
    setCheckOffError(null)
  }, [])
  // A week already in memory renders right away, with no loading step.
  const inMemory = peekWeek(weekStart)
  const state: State = inMemory
    ? { status: 'ready', week: inMemory }
    : result && result.for === weekStart
      ? result
      : { status: 'loading' }
  const proposal = state.status === 'ready' ? (state.week.proposal ?? null) : null
  const waiting = proposal !== null
  const showCurrent = proposal !== null && currentFor === proposal.summary
  // What the grid and Unscheduled show: the proposal's version of the week unless Current plan is picked.
  const shown = state.status === 'ready' ? shownWeek(state.week, !showCurrent) : null
  // The grid scrolls to what the proposal changes, the same spot in both plans.
  const focusMinute =
    state.status === 'ready' && proposal
      ? scrollMinuteFor(changedBlocks(state.week), state.week.week_start, state.week.timezone)
      : null
  const focus = proposal && focusMinute !== null ? { key: proposal.summary, minute: focusMinute } : null
  // What the proposal changes in this week, the selected change (a tile or a changed block), and what the grid draws for them.
  const changes = state.status === 'ready' && proposal ? proposalChanges(state.week.blocks, proposal.blocks, state.week.timezone) : []
  const selected = proposal && selectedChange?.for === proposal.summary ? selectedChange.blockId : null
  const selectChange = (blockId: string) =>
    proposal && setSelectedChange(selected === blockId ? null : { for: proposal.summary, blockId })
  // Select a change outright (the phone's ‹ and ›), where selectChange lets go of one picked twice.
  const pickChange = (blockId: string) => proposal && setSelectedChange({ for: proposal.summary, blockId })
  const selectedRow = changes.find((c) => c.blockId === selected) ?? null
  // The plan toggle, Discard (or Back to edit) and Accept: in the title row on desktop, in the new-plan bar on a phone.
  const controls = proposal
    ? {
        showProposal: !showCurrent,
        answering,
        onShow: (showProposal: boolean) => setCurrentFor(showProposal ? null : proposal.summary),
        onAccept: () => void answerProposal(true),
        backToEdit: draft !== null,
        onDiscard: () => void (draft ? backToEdit() : answerProposal(false)),
      }
    : null
  const compare: Compare | null = proposal
    ? {
        tags: new Map(
          changes.flatMap((c) => {
            const text = showCurrent ? c.tagCurrent : c.tagProposal
            return text === null ? [] : [[c.blockId, { text, arrow: c.arrow }] as const]
          }),
        ),
        selected,
        other: selectedRow ? otherSpot(selectedRow, !showCurrent) : null,
        onSelect: selectChange,
        reveal,
      }
    : null
  // Something the server says once, like "the proposed change was dropped", until dismissed.
  const notice = state.status === 'ready' && state.week !== dismissedNotice ? (state.week.notice ?? null) : null

  useEffect(() => {
    const onPop = () => {
      setWeekStart(weekFromUrl())
      setView(viewFromUrl())
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  // Tapping a check-in notification (web/DESIGN.md, "Notifications"): show its week, and drop `check-in`
  // from the address so Back or a reload doesn't open it again. With the app already open, the service
  // worker's message arrives as CHECK_IN_LINK_EVENT (push.ts) and opens it the same way, without a reload.
  // The service worker also keeps the tapped link (checkInLink.ts, takeTappedCheckInLink), which is read
  // here at startup and each time the app comes to the front: on iOS the address and the message can
  // both be lost. Signed out, this isn't mounted, so the link waits until signing in.
  // Also how a subtask on the Projects page opens its check-in.
  const openLink = useCallback((next: CheckInLink) => {
    setOpen(null)
    setInfo(null)
    setUrl(urlFor('week', mondayOf(next.week)))
    setWeekStart(mondayOf(next.week))
    setView('week')
    setLink(next)
  }, [])
  useEffect(() => {
    if (link) window.history.replaceState(null, '', urlFor('week', mondayOf(link.week)))
    const onLink = (event: Event) => openLink((event as CustomEvent<CheckInLink>).detail)
    const checkTapped = () => {
      if (document.visibilityState !== 'visible') return
      void takeTappedCheckInLink().then((tapped) => {
        if (tapped) openLink(tapped)
      })
    }
    checkTapped()
    window.addEventListener(CHECK_IN_LINK_EVENT, onLink)
    document.addEventListener('visibilitychange', checkTapped)
    return () => {
      window.removeEventListener(CHECK_IN_LINK_EVENT, onLink)
      document.removeEventListener('visibilitychange', checkTapped)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on mount
  }, [])

  // Open the linked check-in once its week has loaded. While a new plan waits, check-ins are blocked, so
  // the link waits too and opens once the plan is accepted or discarded. Only a session answered by hand
  // says "Already checked in"; one the 4-hour rule counted as unanswered opens, to answer late.
  const readyWeek = state.status === 'ready' ? state.week : null
  useEffect(() => {
    if (!link || view !== 'week' || !readyWeek || waiting) return
    if (readyWeek.week_start !== mondayOf(link.week)) return
    const outcome = linkOutcome(readyWeek.blocks, link.blockId, link.do)
    setLink(null)
    if (outcome.kind === 'act') void actOnLinkNow.current(outcome.block, outcome.action)
    else if (outcome.kind === 'open') setCheckingIn(targetFromBlock(outcome.block))
    else if (outcome.kind === 'answered') setInfo({ title: 'Already checked in', body: 'You answered this session already.' })
    else setInfo({ title: 'Nothing to check in', body: "That session isn't on your schedule any more." })
  }, [link, view, readyWeek, waiting])

  /**
   * A notification's button (Part B): "Done" answers Yes for the session, "Finished the whole subtask" also
   * marks its subtask done. A check-off like any other, with the Undo bar. If it fails, the check-in opens.
   */
  async function actOnLink(block: Block, action: 'done' | 'finish') {
    try {
      showSaved(await answerCheckIn(block.id, { answer: 'yes', finish: action === 'finish' }, weekStart))
      setReload((n) => n + 1)
    } catch (error) {
      setPageProblem({ title: "Couldn't check it off", body: error instanceof WeekError ? error.message : "Can't reach the planner." })
      setCheckingIn(targetFromBlock(block))
    }
  }
  // The effect above calls the latest one, which sees the week and handlers of this render.
  const actOnLinkNow = useRef(actOnLink)
  actOnLinkNow.current = actOnLink

  // Frames and rules (on Settings) reach every week, so the Week page fetches its week again
  // each time it is shown after that page. Today saves into this week only, so
  // coming back from it reloads the viewed week without dropping what's in memory.
  const lastView = useRef(view)
  useEffect(() => {
    if (view === 'week' && lastView.current === 'settings') {
      clearWeekCache()
      setResult(undefined)
      setReload((n) => n + 1)
    } else if (view === 'week' && (lastView.current === 'today' || lastView.current === 'projects')) {
      setResult(undefined)
      setReload((n) => n + 1)
    }
    lastView.current = view
  }, [view])

  useEffect(() => {
    let current = true
    loadWeek(weekStart)
      .then((week) => {
        if (current) setResult({ for: weekStart, status: 'ready', week })
        // Warm the neighbors so the arrows are instant. A missing week is normal, so errors are ignored.
        for (const neighbor of [addDays(weekStart, -7), addDays(weekStart, 7)]) {
          loadWeek(neighbor).catch(() => {})
        }
      })
      .catch((error: unknown) => {
        if (current) setResult({ for: weekStart, status: 'error', problem: describe(error, weekStart) })
      })
    return () => {
      current = false
    }
  }, [weekStart, reload])

  async function remove(target: PopoverTarget, scope: DeleteScope) {
    const { itemId, title } = target
    const seriesId = seriesOf(target)
    setPending((ids) => new Set(ids).add(itemId))
    setDeleteErrors((errors) => {
      const rest = { ...errors }
      delete rest[itemId]
      return rest
    })
    try {
      // "This one" on an occurrence deletes the item; the server skips its date so it doesn't come back.
      // "This session" deletes one block and takes its time off the item.
      const week =
        scope === 'session' && target.kind === 'block'
          ? await deleteBlock(target.block.id, weekStart)
          : scope === 'series' && seriesId
            ? await deleteSeries(seriesId, weekStart)
            : await deleteItem(itemId, weekStart)
      if (openItem.current === itemId) setOpen(null)
      // Only replace the displayed week if it's still the one being viewed;
      // other weeks were dropped from the cache and reload when viewed.
      const show = weekAfterDelete(viewing.current, week)
      if (show) {
        setResult({ for: show.week_start, status: 'ready', week: show })
        document.querySelector<HTMLElement>('.week-body')?.focus()
      }
    } catch (error) {
      if (error instanceof WeekError && error.kind === 'missing') {
        // Already gone (say, deleted in another tab): close and reload, no error.
        if (openItem.current === itemId) setOpen(null)
        clearWeekCache()
        setResult(undefined)
        setReload((n) => n + 1)
        return
      }
      const message = error instanceof WeekError ? error.message : "Can't reach the planner."
      if (openItem.current === itemId) setDeleteErrors((errors) => ({ ...errors, [itemId]: message }))
      else setPageProblem({ title: `Couldn't delete ${title}`, body: message })
    } finally {
      setPending((ids) => {
        const rest = new Set(ids)
        rest.delete(itemId)
        return rest
      })
    }
  }

  async function startEdit(target: PopoverTarget, scope: Scope) {
    const { itemId } = target
    const seriesId = seriesOf(target)
    setOpening(itemId)
    setOpenError(null)
    try {
      if (scope === 'series' && seriesId) {
        const series = await getSeries(seriesId)
        setOpen(null)
        const form = formFromSeries(series, today())
        setEditing({ kind: 'series', id: series.id, source: series.source, form, weekStart })
        return
      }
      const item = await getItem(itemId)
      setOpen(null)
      setEditing({
        kind: 'item',
        repeatable: item.series_id === null,
        id: item.id,
        source: item.source,
        form: formFrom(item, today()),
        weekStart: item.week_start,
      })
    } catch (error) {
      if (error instanceof WeekError && error.kind === 'missing') {
        // Already gone: close and reload, as for a delete.
        setOpen(null)
        clearWeekCache()
        setResult(undefined)
        setReload((n) => n + 1)
        return
      }
      setOpenError({ itemId, message: error instanceof WeekError ? error.message : "Can't reach the planner." })
    } finally {
      setOpening(null)
    }
  }

  /**
   * A block was dropped at `start` (Milestone 9). A session moves and locks. A fixed event changes its
   * item's time through the usual edit; a repeating one asks first, "This event only" or "This and following".
   * Resolves once it's done or cancelled, so the grid keeps its outline until then.
   */
  function moveTo(block: Block, start: string, timezone: string): Promise<void> {
    if (!block.fixed) return changeBlock(() => moveBlock(block.id, start, weekStart), `Couldn't move ${block.title}`)
    const failed = `Couldn't move ${block.title}`
    // A started occurrence moves alone: This and following only rebuilds dates that haven't started.
    const started = Date.parse(block.start) <= Date.now()
    if (!block.series_id || started) return changeBlock(() => moveEvent(block, start, timezone, 'one'), failed)
    const anchor = document.querySelector('.drag-ghost')?.getBoundingClientRect() ?? new DOMRect()
    return new Promise((resolve) => {
      setMoveChoice({
        block,
        anchor,
        pick: (scope) => {
          setMoveChoice(null)
          changeBlock(() => moveEvent(block, start, timezone, scope), failed).finally(resolve)
        },
        cancel: () => {
          setMoveChoice(null)
          resolve()
        },
      })
    })
  }

  /** The edit that puts a fixed event at `start`, keeping its length: this date only, or it and the later dates. */
  async function moveEvent(block: Block, start: string, timezone: string, scope: 'one' | 'following'): Promise<Week> {
    const end = new Date(Date.parse(start) + Date.parse(block.end) - Date.parse(block.start)).toISOString()
    const [from, to] = [toLocal(start, timezone), toLocal(end, timezone)]
    if (scope === 'following' && block.series_id) {
      const series = await getSeries(block.series_id)
      const date = block.occurrence_date ?? toLocal(block.start, timezone).date
      const form = movedSeries(formFromSeries(series, today()), date, from, to)
      // From the earlier of its date and where it was dropped, so a drop to an earlier day is included.
      const fromDate = from.date < date ? from.date : date
      return splitSeries(series.id, fromDate, toSeriesRequest(form, weekStart), weekStart)
    }
    const item = await getItem(block.item_id)
    return updateItem(item.id, toRequest(movedEvent(formFrom(item, today()), from, to), mondayOf(from.date)), weekStart)
  }

  /** Move, unlock or add time to a session by hand (Milestone 9). Shows the saved week or the new plan that comes back. */
  async function changeBlock(change: () => Promise<Week>, failed: string) {
    try {
      showSaved(await change())
    } catch (error) {
      setPageProblem({ title: failed, body: error instanceof WeekError ? error.message : "Can't reach the planner." })
    }
  }

  /** Show a saved week. `from` is the dialog that made it, kept for Back to edit while its new plan waits. */
  function showSaved(week: Week, from: Draft | null = null) {
    setResult({ for: weekStart, status: 'ready', week })
    setDraft(week.proposal ? from : null)
    // A new plan that moves nothing in this week opens on the first week it does change.
    const changed = weekWithChanges(week)
    if (changed) goTo(changed)
    // An older check-off's Undo can't run while a new plan waits (unchecking, say), so its bar goes.
    if (week.proposal) setCheckOff(null)
    // Any change can add or settle check-ins; this week is already fresh, so don't reload it.
    lastPending.current = null
    refreshCheckIns()
  }

  /** The check-off bar's Undo or Pull in (Part B). Every page loads again, since either can change any of them. */
  async function answerCheckOff(action: 'undo' | 'pull') {
    const freed = checkOff?.freed
    setCheckOffBusy(action)
    setCheckOffError(null)
    try {
      const week =
        action === 'undo' || !freed?.pull ? await undoLast(weekStart) : await pullIn(freed.spans[0], freed.pull.id, weekStart)
      showSaved(week)
      setReload((n) => n + 1)
      setCheckOff(null)
      if (week.proposal) show('week') // Pull in moved other sessions: accept or discard there
    } catch (error) {
      setCheckOffError(error instanceof WeekError ? error.message : "Can't reach the planner.")
    } finally {
      setCheckOffBusy(null)
    }
  }

  /** Accept or Discard the new plan. True once nothing waits any more. */
  async function answerProposal(accept: boolean): Promise<boolean> {
    const summary = proposal?.summary ?? ''
    setAnswering(accept ? 'accept' : 'discard')
    setProposalError(null)
    try {
      showSaved(accept ? await acceptProposal(weekStart, proposal?.version ?? 0) : await discardProposal(weekStart))
      return true
    } catch (error) {
      // The new plan moved on while it was shown (the check-in job counted a session as unanswered and
      // carried that into it): nothing was saved. Show the updated plan, still waiting, with Back to edit
      // kept, and say why, so Accept is only ever pressed on the plan on screen.
      if (accept && error instanceof WeekError && error.kind === 'updated') {
        setPageProblem({ title: 'The new plan was updated', body: error.message })
        clearWeekCache()
        setResult(undefined)
        setReload((n) => n + 1)
        return false
      }
      // Nothing waits any more (say, a check-in saved on its own), or Accept found the schedule changed
      // since the plan was made and dropped it (409): show the week as it is now.
      const stale = accept && error instanceof WeekError && error.kind === 'confirm'
      if ((error instanceof WeekError && error.kind === 'missing') || stale) {
        if (stale) setPageProblem({ title: "Couldn't accept the new plan", body: error.message })
        clearWeekCache()
        setResult(undefined)
        setDraft(null)
        setReload((n) => n + 1)
        return true
      }
      setProposalError({ for: summary, message: error instanceof WeekError ? error.message : "Can't reach the planner." })
      return false
    } finally {
      setAnswering(null)
    }
  }

  /** Back to edit (or Esc): drop the new plan and reopen the dialog that made it, as it was. */
  async function backToEdit() {
    const kept = draft
    if (!kept || !(await answerProposal(false))) return
    setResume(kept)
    if (kept.kind === 'newItem') setAdding(true)
    else if (kept.kind === 'editItem') setEditing(kept.editing)
    else if (kept.kind === 'checkIn') setCheckingIn(kept.target)
    show(draftView(kept))
  }

  const pageResume = (kinds: Draft['kind'][]) => (resume && kinds.includes(resume.kind) ? resume : null)
  const clearResume = useCallback(() => setResume(null), [])

  function go(days: number) {
    goTo(addDays(weekStart, days))
  }

  function goTo(next: DateString) {
    if (next === latestWeek.current) return
    latestWeek.current = next
    setUrl(urlFor(view, next))
    setWeekStart(next)
  }

  // Keyboard shortcuts for the whole app (web/DESIGN.md, "Keyboard shortcuts"). The item
  // popover and the Settings page handle their own keys.
  useShortcuts(view, (action) => {
    switch (action.type) {
      case 'tab':
        show(action.view)
        return true
      case 'help':
        toggleHelp()
        return true
      case 'newItem':
        if (state.status !== 'ready' || waiting) return false
        setAdding(true)
        return true
      case 'newProject':
        if (waiting) return false
        setAddingProject(true)
        return true
      case 'moveWeek':
        go(action.days)
        return true
      case 'thisWeek':
        goTo(mondayOf(today()))
        return true
      case 'switchPlan':
        // Same as clicking the plan toggle; nothing to switch without a proposal.
        if (!proposal) return false
        setCurrentFor(showCurrent ? null : proposal.summary)
        return true
      case 'acceptPlan':
        // Same as clicking Accept, which only works while the new plan is on screen, so A saves what you see.
        if (!proposal || answering || showCurrent) return false
        answerProposal(true)
        return true
      case 'discardPlan':
        // Same as clicking Back to edit, or Discard when no dialog made the new plan; nothing to do
        // without a proposal, or while one is being answered.
        if (!proposal || answering) return false
        if (draft) backToEdit()
        else answerProposal(false)
        return true
      case 'edit':
      case 'delete':
        return !waiting && actOnPointedBlock(action.type)
      default:
        return false
    }
  })

  /** E or Delete on the block under the mouse (or with focus): Delete opens its popover on the confirm
   * step; E edits a one-off item right away, or asks "Edit which?" for a series. With a popover open,
   * only another block counts; the popover's own block (or none) is left to the popover. */
  function actOnPointedBlock(action: 'edit' | 'delete'): boolean {
    const element = pointedBlock()
    if (state.status !== 'ready' || !element) return false
    if (open?.kind === 'block' && open.block.id === element.dataset.blockId) return false
    const block = state.week.blocks.find((b) => b.id === element.dataset.blockId)
    if (!block) return false
    const target: PopoverTarget = { kind: 'block', itemId: block.item_id, title: block.title, block, opener: element }
    if (block.deleted) {
      setOpen(target) // a deleted item's kept session: says so, with nothing to do
    } else if (action === 'delete') {
      setOpen({ ...target, startAt: 'confirm' })
    } else if (!block.editable) {
      setOpen(target) // says why it can't be edited
    } else if (block.series_id && state.week.series.some((r) => r.id === block.series_id)) {
      setOpen({ ...target, startAt: 'pickEdit' })
    } else {
      setOpen(target) // shows "Opening..." and any error, and closes when the dialog opens
      startEdit(target, 'one')
    }
    return true
  }

  function show(next: View) {
    if (next === view) return
    if (next === 'settings' && isPagerView(view)) setSettingsFrom(view)
    setOpen(null)
    setUrl(urlFor(next, latestWeek.current))
    setView(next)
  }

  /** The bottom bar's New (phone layout): New project on Projects, else New item on the Week page. */
  function newFromBar() {
    const action = newAction(view)
    if (action.kind === 'newProject') {
      setAddingProject(true)
      return
    }
    if (action.switchToWeek) show('week')
    setAdding(true)
  }

  const tab = (name: View, label: string) => (
    <a
      className={view === name ? 'tab active' : 'tab'}
      href={urlFor(name, weekStart)}
      aria-current={view === name ? 'page' : undefined}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return // new tab or window
        event.preventDefault()
        show(name)
      }}
    >
      {label}
    </a>
  )

  const checkOffBar = (done: CheckOff & { key: number }) => (
    <CheckOffBar
      key={done.key}
      checkOff={done}
      busy={checkOffBusy}
      error={checkOffError}
      onUndo={() => answerCheckOff('undo')}
      onPull={() => answerCheckOff('pull')}
      onClose={closeCheckOff}
    />
  )

  // The pages. On a phone, Today, Week and Projects sit side by side in the Pager's strip, all rendered;
  // otherwise only the one shown renders. On a phone Settings lies over the strip, which stays on the page it
  // was opened from, so swiping Settings away shows that page under it.
  const pagerView = phone ? (isPagerView(view) ? view : settingsFrom) : null
  const pager = pagerView !== null
  const projectsPage = (
    <ProjectsPage
      week={weekStart}
      timezone={state.status === 'ready' ? state.week.timezone : Intl.DateTimeFormat().resolvedOptions().timeZone}
      slotMin={state.status === 'ready' ? state.week.slot_min : null}
      active={view === 'projects'}
      waiting={waiting}
      adding={addingProject}
      onAdded={() => setAddingProject(false)}
      onSaved={(week, from) => {
        // A project change is a new plan: show it on the Week page to accept or discard.
        setAddingProject(false)
        showSaved(week, from)
        show('week')
      }}
      resume={pageResume(['project'])}
      onResumed={clearResume}
      onSettings={() => show('settings')}
      onCheckIn={(blockId, week) => openLink({ blockId, week })}
      reload={reload}
      onChecked={(week) => showSaved(week)}
    />
  )
  const todayPage = (
    <TodayPage
      checkIns={checkIns}
      reload={reload}
      active={view === 'today'}
      onSaved={() => {
        // Any change can add or settle check-ins. A plan proposed here came from no dialog on the
        // Week page, so it gets Discard, not Back to edit.
        setDraft(null)
        lastPending.current = null
        refreshCheckIns()
      }}
      onShowWeek={() => show('week')}
      onSettings={() => show('settings')}
    />
  )
  const settingsPage = (
    <RulesPage
      week={weekStart}
      backLabel={PAGE_NAMES[settingsFrom]}
      onBack={() => show(settingsFrom)}
      onChanged={(from) => {
        // The Week page loads the new plan; the dialog's form waits with it for Back to edit.
        setDraft(from)
        show('week')
      }}
      resume={pageResume(['frame', 'rule'])}
      onResumed={clearResume}
      account={account}
      notifications={notifications}
    />
  )
  const weekPage = (
    <main className="content week-page">
      <div className="title-row">
        <div className="title-block">
          <span className="eyebrow">
            {proposal ? (showCurrent ? 'Your current plan' : `Previewing: ${proposal.summary}`) : 'Your week'}
          </span>
          <h1 className="page-title">{weekTitle(weekStart)}</h1>
        </div>
        {controls && <CompareControls {...controls} />}
        <div className="week-nav">
          <SettingsButton onClick={() => show('settings')} />
          <button type="button" className="icon-button" onClick={() => go(-7)} aria-label="Previous week">
            <Chevron direction="left" />
          </button>
          <button type="button" className="icon-button" onClick={() => go(7)} aria-label="Next week">
            <Chevron direction="right" />
          </button>
        </div>
      </div>

      {pageProblem && <Banner {...pageProblem} onDismiss={() => setPageProblem(null)} />}
      {info && <Banner {...info} tone="neutral" onDismiss={() => setInfo(null)} />}
      {notice && state.status === 'ready' && (
        <Banner title="Proposed change dropped" body={notice} onDismiss={() => setDismissedNotice(state.week)} />
      )}
      {state.status === 'ready' && (
        <CheckInBanner
          checkIns={checkIns}
          timezone={state.week.timezone}
          blocked={waiting ? 'Accept or Discard the proposed change first' : null}
          onCheckIn={setCheckingIn}
        />
      )}
      {state.status === 'loading' && <p className="loading">Loading...</p>}
      {state.status === 'error' && <Banner {...state.problem} />}
      {state.status === 'ready' && proposal && (
        <ChangesCard
          proposal={proposal}
          changes={changes}
          showProposal={!showCurrent}
          selected={selected}
          error={proposalError?.for === proposal.summary ? proposalError.message : null}
          onSelect={(blockId) => {
            selectChange(blockId)
            setReveal((n) => n + 1)
          }}
          onShowWeek={goTo}
        />
      )}
      {state.status === 'ready' && (
        <>
          <WeekGrid
            week={shown ?? state.week}
            focus={focus}
            compare={compare}
            onOpen={(block, opener) => setOpen({ kind: 'block', itemId: block.item_id, title: block.title, block, opener })}
            onAdd={
              waiting
                ? undefined
                : (date, minutes, lengthMin) => {
                    setOpen(null)
                    setAddStart(formAt(date, minutes, lengthMin, weekStart, today()))
                    setAdding(true)
                  }
            }
            onMove={
              waiting
                ? undefined
                : (block, start) => {
                    setOpen(null)
                    return moveTo(block, start, state.week.timezone)
                  }
            }
            moveBlocked={waiting ? 'Answer the new plan first (A or Esc)' : undefined}
          />
          {(shown ?? state.week).unscheduled.length > 0 && (
            <section aria-labelledby="unscheduled-label">
              <h2 id="unscheduled-label" className="section-label">
                Unscheduled
              </h2>
              <ul className="list-card">
                {(shown ?? state.week).unscheduled.map((item) => (
                  <li key={item.id} className="list-row">
                    <div className="row-text">
                      <span className="row-title">{item.title}</span>
                      {(item.estimate_min !== null || item.reason) && (
                        <span className="row-sub">
                          {item.estimate_min !== null && estimateLabel(item.estimate_min)}
                          {item.estimate_min !== null && item.reason && ' · '}
                          {item.reason && <span className="row-reason">{item.reason}</span>}
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      className="more-button"
                      aria-label={`More about ${item.title}`}
                      aria-haspopup="dialog"
                      onClick={(event) =>
                        setOpen({ kind: 'unscheduled', itemId: item.id, title: item.title, item, opener: event.currentTarget })
                      }
                    >
                      <Dots />
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </main>
  )

  return (
    <>
      <nav className="top-bar" aria-label="Main">
        {tab('today', 'Today')}
        {tab('week', 'Week')}
        {tab('projects', 'Projects')}
        {tab('settings', 'Settings')}
        <div className="top-bar-actions">
          <button
            type="button"
            className="help-button"
            popoverTarget={HELP_ID}
            aria-label="Keyboard shortcuts"
            title="Keyboard shortcuts (?)"
          >
            ?
          </button>
          {view === 'projects' && (
            <button
              type="button"
              className="primary-button"
              onClick={() => setAddingProject(true)}
              disabled={waiting}
              title={waiting ? 'Accept or Discard the proposed change first' : undefined}
            >
              New project
            </button>
          )}
          {view === 'week' && (
            <button
              type="button"
              className="primary-button"
              onClick={() => setAdding(true)}
              disabled={state.status !== 'ready' || waiting}
              title={waiting ? 'Accept or Discard the proposed change first' : undefined}
            >
              New item
            </button>
          )}
        </div>
      </nav>
      {checkOff && !phone && checkOffBar(checkOff)}
      {/* Phone layout: the check-off bar, the new-plan bar (on Week, while a plan waits) and the tab bar, fixed to the bottom. */}
      <div className="phone-dock">
        {checkOff && phone && checkOffBar(checkOff)}
        {view === 'week' && controls && (
          <ProposalBar
            changes={changes}
            selected={selected}
            onPick={(blockId) => {
              pickChange(blockId)
              setReveal((n) => n + 1)
            }}
            onDeselect={() => setSelectedChange(null)}
            controls={controls}
          />
        )}
        <BottomBar
          view={view}
          settingsFrom={settingsFrom}
          hrefFor={(name) => urlFor(name, weekStart)}
          onShow={show}
          onNew={newFromBar}
          newBlocked={waiting ? 'Accept or Discard the proposed change first' : null}
        />
      </div>
      <NotificationsBanner notifications={notifications} />
      <ShortcutsHelp />

      {view === 'settings' && (phone ? <SettingsSwipe onBack={() => show(settingsFrom)}>{settingsPage}</SettingsSwipe> : settingsPage)}

      {!pager && view === 'projects' && projectsPage}

      {!pager && view === 'today' && todayPage}

      {view === 'week' && adding && state.status === 'ready' && (
        <NewItemDialog
          weekStart={weekStart}
          timezone={state.week.timezone}
          frames={state.week.frames}
          slotMin={state.week.slot_min}
          start={addStart ?? undefined}
          draft={resume?.kind === 'newItem' ? resume.form : undefined}
          onClose={() => {
            setAdding(false)
            setAddStart(null)
            setResume(null)
          }}
          onSaved={(week, form) => showSaved(week, { kind: 'newItem', form })}
        />
      )}

      {view === 'week' && checkingIn && state.status === 'ready' && (
        <CheckInDialog
          key={checkingIn.block_id}
          target={checkingIn}
          timezone={state.week.timezone}
          weekStart={weekStart}
          frames={state.week.frames}
          slotMin={state.week.slot_min}
          backLabel="Week"
          draft={resume?.kind === 'checkIn' ? resume : undefined}
          onClose={() => {
            setCheckingIn(null)
            setResume(null)
          }}
          onSaved={(week, sent) => showSaved(week, { kind: 'checkIn', target: checkingIn, ...sent })}
        />
      )}

      {view === 'week' && editing && state.status === 'ready' && (
        <NewItemDialog
          key={editing.id}
          weekStart={weekStart}
          timezone={state.week.timezone}
          frames={state.week.frames}
          slotMin={state.week.slot_min}
          editing={editing}
          draft={resume?.kind === 'editItem' ? resume.form : undefined}
          onClose={() => {
            setEditing(null)
            setResume(null)
          }}
          onSaved={(week, form) => {
            showSaved(week, { kind: 'editItem', editing, form })
            // The block it came from may have moved, so focus goes to the grid.
            requestAnimationFrame(() => document.querySelector<HTMLElement>('.week-body')?.focus())
          }}
        />
      )}

      {pagerView ? (
        <Pager
          view={pagerView}
          show={show}
          covered={view === 'settings'}
          pages={{ today: todayPage, week: weekPage, projects: projectsPage }}
        />
      ) : (
        view === 'week' && weekPage
      )}

      {view === 'week' && open && state.status === 'ready' && (
        <ItemPopover
          key={open.kind === 'block' ? open.block.id : open.itemId}
          target={open}
          timezone={state.week.timezone}
          slotMin={state.week.slot_min}
          repeat={state.week.series.find((r) => r.id === seriesOf(open)) ?? null}
          deleting={pending.has(open.itemId)}
          waiting={waiting}
          error={deleteErrors[open.itemId] ?? null}
          opening={opening === open.itemId}
          openError={openError?.itemId === open.itemId ? openError.message : null}
          onEdit={(scope) => startEdit(open, scope)}
          onDelete={(scope) => remove(open, scope)}
          onCheckIn={(block) => {
            setOpen(null)
            setCheckingIn(targetFromBlock(block))
          }}
          onExtend={(block) => {
            setOpen(null)
            changeBlock(() => extendBlock(block.id, weekStart), `Couldn't add time to ${block.title}`)
          }}
          onUnlock={(block) => {
            setOpen(null)
            changeBlock(() => unlockBlock(block.id, weekStart), `Couldn't unlock ${block.title}`)
          }}
          onMarkDone={(block) => {
            setOpen(null)
            changeBlock(() => answerCheckIn(block.id, { answer: 'yes' }, weekStart), `Couldn't mark ${block.title} done`)
          }}
          onUncheck={(block) => {
            setOpen(null)
            changeBlock(() => uncheckBlock(block.id, weekStart), `Couldn't uncheck ${block.title}`)
          }}
          onClose={closePopover}
        />
      )}

      {moveChoice && (
        <MoveChoice
          title={moveChoice.block.title}
          anchor={moveChoice.anchor}
          onPick={moveChoice.pick}
          onCancel={moveChoice.cancel}
        />
      )}
    </>
  )
}

/** The stored series a popover's item is an occurrence of, if any. */
function seriesOf(target: PopoverTarget): string | null {
  return (target.kind === 'block' ? target.block.series_id : target.item.series_id) ?? null
}

/** What to tell the user when a week can't be shown. */
function describe(error: unknown, weekStart: DateString): Problem {
  if (error instanceof WeekError && error.kind === 'missing') {
    return { title: `Nothing to show for ${weekTitle(weekStart)} yet`, body: error.message }
  }
  if (error instanceof WeekError) {
    return { title: "This week couldn't be loaded", body: error.message }
  }
  return { title: "Can't reach the planner", body: 'Start it with uv run mycal-api in solver/.' }
}

/** A page banner: orange (attention) when something needs you, neutral when it's only a note. */
function Banner({ title, body, onDismiss, tone = 'attention' }: Problem & { onDismiss?: () => void; tone?: 'attention' | 'neutral' }) {
  return (
    <div className={tone === 'neutral' ? 'banner neutral' : 'banner'} role="status">
      <div>
        <p className="banner-title">{title}</p>
        <p className="banner-body">{body}</p>
      </div>
      {onDismiss && (
        <button type="button" className="banner-close" aria-label="Dismiss" onClick={onDismiss}>
          ×
        </button>
      )}
    </div>
  )
}

function Dots() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      {[4, 9, 14].map((x) => (
        <circle key={x} cx={x} cy="9" r="1.5" fill="none" stroke="var(--text-muted)" strokeWidth="1.5" />
      ))}
    </svg>
  )
}

function Chevron({ direction }: { direction: 'left' | 'right' }) {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path
        d={direction === 'left' ? 'M11 4 6 9l5 5' : 'M7 4l5 5-5 5'}
        fill="none"
        stroke="var(--text)"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}
