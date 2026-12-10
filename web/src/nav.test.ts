/// <reference types="node" />
// Node's types only for this test, which reads index.css (vitest gives CSS imports no text).
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { barTab, newAction } from './nav'
import { PHONE_QUERY } from './usePhone'

describe('newAction', () => {
  it('adds a project on Projects', () => {
    expect(newAction('projects')).toEqual({ kind: 'newProject' })
  })

  it('adds an item in place on Week', () => {
    expect(newAction('week')).toEqual({ kind: 'newItem', switchToWeek: false })
  })

  it('adds an item on the Week page from Today and Frames and rules', () => {
    expect(newAction('today')).toEqual({ kind: 'newItem', switchToWeek: true })
    expect(newAction('rules')).toEqual({ kind: 'newItem', switchToWeek: true })
  })
})

describe('barTab', () => {
  it('lights Week for Frames and rules, which has no tab of its own', () => {
    expect(barTab('rules')).toBe('week')
    expect(barTab('today')).toBe('today')
    expect(barTab('projects')).toBe('projects')
  })
})

describe('PHONE_QUERY', () => {
  it('matches the phone layout breakpoint in index.css', () => {
    const css = readFileSync(new URL('./index.css', import.meta.url), 'utf8')
    expect(css).toContain(`/* Phone layout (web/DESIGN.md, "Phone layout") */\n\n@media ${PHONE_QUERY} {`)
  })
})
