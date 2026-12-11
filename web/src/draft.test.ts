import { describe, expect, it } from 'vitest'
import { draftView, type Draft } from './draft'
import { emptyFrameForm } from './frameForm'
import { emptyForm } from './itemForm'
import { emptyProjectForm } from './projectForm'

describe('Back to edit', () => {
  it('reopens each dialog on the page it lives on', () => {
    const item = emptyForm('2026-11-16', '2026-11-17')
    const drafts: [Draft, string][] = [
      [{ kind: 'newItem', form: item }, 'week'],
      [{ kind: 'project', form: emptyProjectForm('2026-11-17') }, 'projects'],
      [{ kind: 'frame', form: emptyFrameForm() }, 'settings'],
    ]
    for (const [draft, view] of drafts) expect(draftView(draft)).toBe(view)
  })
})
