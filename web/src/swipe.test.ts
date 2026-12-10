import { describe, expect, it } from 'vitest'
import { isPagerView, pageAt } from './swipe'

describe('pageAt', () => {
  it('finds the page the strip is nearest to', () => {
    expect(pageAt(0, 390, 3)).toBe(0)
    expect(pageAt(390, 390, 3)).toBe(1)
    expect(pageAt(600, 390, 3)).toBe(2)
    expect(pageAt(500, 390, 3)).toBe(1)
  })

  it('stays within the pages, also while iOS bounces past an end', () => {
    expect(pageAt(-40, 390, 3)).toBe(0)
    expect(pageAt(900, 390, 3)).toBe(2)
    expect(pageAt(100, 0, 3)).toBe(0)
  })
})

describe('isPagerView', () => {
  it('leaves Frames and rules out of the pager', () => {
    expect(isPagerView('today')).toBe(true)
    expect(isPagerView('projects')).toBe(true)
    expect(isPagerView('rules')).toBe(false)
  })
})
