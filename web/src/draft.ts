// What a dialog held when its save came back as a new plan, so "Back to edit" (or Esc) on the
// compare view can drop that plan and reopen the dialog as it was. See web/DESIGN.md, "Compare view".

import type { ProjectOut } from './api'
import type { CheckInForm, CheckInTarget } from './checkIn'
import type { FrameForm, FrameOut } from './frameForm'
import type { ItemForm } from './itemForm'
import type { ProjectForm } from './projectForm'
import type { RuleForm, RuleOut } from './ruleForm'
import type { DateString } from './time'

/** The item being edited, as the Edit item dialog takes it. */
export interface EditingItem {
  kind: 'item' | 'series'
  repeatable?: boolean
  id: string
  source: string | null
  form: ItemForm // as stored, to tell whether its time changed
  weekStart: DateString
}

/** A catch-up item changed in the check-in dialog, and the week it belongs to. */
export interface CatchUpDraft {
  form: ItemForm
  weekStart: DateString
}

export type Draft =
  | { kind: 'newItem'; form: ItemForm }
  | { kind: 'editItem'; editing: EditingItem; form: ItemForm }
  | { kind: 'checkIn'; target: CheckInTarget; form: CheckInForm; catchUp: CatchUpDraft | null }
  | { kind: 'project'; editing?: ProjectOut; form: ProjectForm }
  | { kind: 'frame'; editing?: FrameOut; form: FrameForm }
  | { kind: 'rule'; editing?: RuleOut; form: RuleForm }

/** The page a draft's dialog lives on. */
export function draftView(draft: Draft): 'week' | 'projects' | 'settings' {
  if (draft.kind === 'project') return 'projects'
  if (draft.kind === 'frame' || draft.kind === 'rule') return 'settings'
  return 'week'
}
