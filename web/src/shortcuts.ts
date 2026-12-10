// Keyboard shortcuts as pure logic: which action a key press means, given
// where you are. Components act on their own actions through useShortcuts.
// See web/DESIGN.md, "Keyboard shortcuts".

export type Action =
  | { type: 'tab'; view: View }
  | { type: 'newItem' }
  | { type: 'newProject' }
  | { type: 'moveWeek'; days: -7 | 7 }
  | { type: 'thisWeek' }
  | { type: 'switchPlan' }
  | { type: 'discardPlan' }
  | { type: 'acceptPlan' }
  | { type: 'newFrame' }
  | { type: 'newRule' }
  | { type: 'help' }
  | { type: 'edit' }
  | { type: 'delete' }

export interface KeyPress {
  key: string
  metaKey: boolean
  ctrlKey: boolean
  altKey: boolean
  target: EventTarget | null
}

/** The app's pages, in tab order: 1 Today, 2 Week, 3 Projects, 4 Frames and rules. */
export type View = 'today' | 'week' | 'projects' | 'rules'

export interface Where {
  view: View
  dialogOpen: boolean // a modal dialog (adding or editing) is open
  popoverOpen: boolean // the item details popover is open
  anyPopoverOpen: boolean // any popover is open (item details, Move which?, the shortcuts list): Escape closes it
  onBlock: boolean // a block is under the mouse or has keyboard focus
}

/** The shortcuts as the help panel lists them, in order. */
export const SHORTCUTS: { keys: string[]; label: string; where: string }[] = [
  { keys: ['1'], label: 'Today', where: 'Anywhere' },
  { keys: ['2'], label: 'Week', where: 'Anywhere' },
  { keys: ['3'], label: 'Projects', where: 'Anywhere' },
  { keys: ['4'], label: 'Frames and rules', where: 'Anywhere' },
  { keys: ['N'], label: 'New item (New project on Projects)', where: 'Week, Projects' },
  { keys: ['←', 'K'], label: 'Previous week', where: 'Week' },
  { keys: ['→', 'J'], label: 'Next week', where: 'Week' },
  { keys: ['T'], label: 'This week', where: 'Week' },
  { keys: ['S'], label: 'Switch between the current and new plan', where: 'Week, while a change waits' },
  { keys: ['A'], label: 'Accept the new plan', where: 'Week, while the new plan shows' },
  { keys: ['Esc'], label: 'Back to edit (or Discard the new plan)', where: 'Week, while a change waits' },
  { keys: ['E'], label: 'Edit the item', where: 'Pointing at a block, or its details' },
  { keys: ['Delete', 'D'], label: 'Delete the item (asks first)', where: 'Pointing at a block, or its details' },
  { keys: ['F'], label: 'New frame', where: 'Frames and rules' },
  { keys: ['R'], label: 'New rule', where: 'Frames and rules' },
  { keys: ['?'], label: 'These shortcuts', where: 'Anywhere' },
]

const TEXT_INPUTS = new Set(['text', 'search', 'email', 'number', 'password', 'tel', 'url', 'date', 'time', 'datetime-local', 'month', 'week'])

/** Whether the key press lands in a place you type into, where every key is just text. */
export function isTyping(target: EventTarget | null): boolean {
  if (!target || typeof (target as Element).tagName !== 'string') return false
  const element = target as HTMLElement
  const tag = element.tagName.toLowerCase()
  if (tag === 'textarea' || tag === 'select' || element.isContentEditable) return true
  return tag === 'input' && TEXT_INPUTS.has(((element as HTMLInputElement).type || 'text').toLowerCase())
}

/**
 * The action a key press means, or null to leave it alone. Nothing happens
 * while typing or while a dialog is open, and a key held with Cmd, Ctrl or
 * Alt is left to the browser. While the item popover is open, only its own
 * keys (E, Delete) and ? count, so arrows don't move the week out from under it.
 * Without the popover, E and Delete act on the block under the mouse or with focus.
 */
export function shortcutFor(press: KeyPress, where: Where): Action | null {
  if (press.metaKey || press.ctrlKey || press.altKey) return null
  if (where.dialogOpen || isTyping(press.target)) return null
  const key = press.key.length === 1 ? press.key.toLowerCase() : press.key

  if (key === '?') return { type: 'help' }
  // Escape closes an open popover first; only with none open does it discard a waiting new plan.
  if (key === 'Escape') return where.view === 'week' && !where.anyPopoverOpen ? { type: 'discardPlan' } : null
  if (where.popoverOpen) {
    if (key === 'e') return { type: 'edit' }
    if (key === 'Delete' || key === 'Backspace' || key === 'd') return { type: 'delete' }
    return null
  }
  if (where.view === 'week' && where.onBlock) {
    if (key === 'e') return { type: 'edit' }
    if (key === 'Delete' || key === 'Backspace' || key === 'd') return { type: 'delete' }
  }
  if (key === '1') return { type: 'tab', view: 'today' }
  if (key === '2') return { type: 'tab', view: 'week' }
  if (key === '3') return { type: 'tab', view: 'projects' }
  if (key === '4') return { type: 'tab', view: 'rules' }

  if (where.view === 'week') {
    if (key === 'n') return { type: 'newItem' }
    if (key === 'ArrowLeft' || key === 'k') return { type: 'moveWeek', days: -7 }
    if (key === 'ArrowRight' || key === 'j') return { type: 'moveWeek', days: 7 }
    if (key === 't') return { type: 'thisWeek' }
    if (key === 's') return { type: 'switchPlan' } // the page acts only while a proposal waits
    if (key === 'a') return { type: 'acceptPlan' } // and only while the new plan shows, like the Accept button
  } else if (where.view === 'projects') {
    if (key === 'n') return { type: 'newProject' }
  } else if (where.view === 'rules') {
    if (key === 'f') return { type: 'newFrame' }
    if (key === 'r') return { type: 'newRule' }
  }
  return null
}
