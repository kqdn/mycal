import { describe, expect, it } from 'vitest'
import { dragOffset, isPagerView, lockDirection, pageAt, releaseGoes } from './swipe'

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

describe('lockDirection', () => {
  it('waits until the finger has moved a little', () => {
    expect(lockDirection(6, 3)).toBeNull()
  })

  it('locks to sideways only when clearly more sideways than up or down, so scrolling never switches pages', () => {
    expect(lockDirection(-20, 5)).toBe('side')
    expect(lockDirection(20, -10)).toBe('side')
    expect(lockDirection(15, 12)).toBe('vertical')
    expect(lockDirection(2, 30)).toBe('vertical')
  })
})

describe('dragOffset', () => {
  it('follows the finger, or resists where there is no page to go to', () => {
    expect(dragOffset(-90, true)).toBe(-90)
    expect(dragOffset(90, false)).toBe(30)
  })
})

describe('releaseGoes', () => {
  it('goes once the drag is past 30% of the screen, however slow', () => {
    expect(releaseGoes(-120, 390, 0)).toBe(true)
    expect(releaseGoes(-110, 390, 0)).toBe(false)
  })

  it('goes on a quick flick the same way, at least 60px', () => {
    expect(releaseGoes(-70, 390, -0.8)).toBe(true)
    expect(releaseGoes(-40, 390, -1.2)).toBe(false) // too short
    expect(releaseGoes(-70, 390, 0.8)).toBe(false) // flicked back the other way
    expect(releaseGoes(-70, 390, -0.2)).toBe(false) // too slow
  })
})
