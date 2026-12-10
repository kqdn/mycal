import { describe, expect, it } from 'vitest'
import { dragOffset, lockDirection, releaseGoes, swipeNeighbor } from './swipe'

describe('swipeNeighbor', () => {
  it('goes to the next page on a leftward swipe and back on a rightward one', () => {
    expect(swipeNeighbor('today', -80)).toBe('week')
    expect(swipeNeighbor('week', -80)).toBe('projects')
    expect(swipeNeighbor('week', 80)).toBe('today')
    expect(swipeNeighbor('projects', 80)).toBe('week')
  })

  it("doesn't wrap around at either end", () => {
    expect(swipeNeighbor('today', 80)).toBeNull()
    expect(swipeNeighbor('projects', -80)).toBeNull()
  })

  it('leaves Frames and rules out of the order', () => {
    expect(swipeNeighbor('rules', -80)).toBeNull()
    expect(swipeNeighbor('rules', 80)).toBeNull()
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
