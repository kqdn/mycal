/// <reference types="node" />
// Node's types only for this test, which reads index.css (vitest gives CSS imports no text).
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { barTab, newAction, viewFromParam } from './nav'
import { PHONE_QUERY } from './usePhone'

describe('newAction', () => {
  it('adds a project on Projects', () => {
    expect(newAction('projects')).toEqual({ kind: 'newProject' })
  })

  it('adds an item in place on Week', () => {
    expect(newAction('week')).toEqual({ kind: 'newItem', switchToWeek: false })
  })

  it('adds an item on the Week page from Today and Settings', () => {
    expect(newAction('today')).toEqual({ kind: 'newItem', switchToWeek: true })
    expect(newAction('settings')).toEqual({ kind: 'newItem', switchToWeek: true })
  })
})

describe('barTab', () => {
  it('lights the page Settings was opened from, since Settings has no tab of its own', () => {
    expect(barTab('settings', 'today')).toBe('today')
    expect(barTab('settings', 'projects')).toBe('projects')
    expect(barTab('settings', 'week')).toBe('week')
  })

  it('lights the page itself otherwise', () => {
    expect(barTab('today', 'projects')).toBe('today')
    expect(barTab('projects', 'week')).toBe('projects')
  })
})

describe('viewFromParam', () => {
  it('reads the page from the view param, anything else the week', () => {
    expect(viewFromParam('today')).toBe('today')
    expect(viewFromParam('projects')).toBe('projects')
    expect(viewFromParam('settings')).toBe('settings')
    expect(viewFromParam(null)).toBe('week')
    expect(viewFromParam('nonsense')).toBe('week')
  })

  it("still opens Settings from an old ?view=rules link", () => {
    expect(viewFromParam('rules')).toBe('settings')
  })
})

describe('PHONE_QUERY', () => {
  it('matches the phone layout breakpoint in index.css', () => {
    const css = readFileSync(new URL('./index.css', import.meta.url), 'utf8')
    expect(css).toContain(`/* Phone layout (web/DESIGN.md, "Phone layout") */\n\n@media ${PHONE_QUERY} {`)
  })
})
