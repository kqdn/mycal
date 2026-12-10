import { describe, expect, it } from 'vitest'
import { swipeTarget } from './swipe'

describe('swipeTarget', () => {
  it('goes to the next page on a leftward swipe and back on a rightward one', () => {
    expect(swipeTarget('today', -80, 5)).toBe('week')
    expect(swipeTarget('week', -80, 5)).toBe('projects')
    expect(swipeTarget('week', 80, 5)).toBe('today')
    expect(swipeTarget('projects', 80, -5)).toBe('week')
  })

  it("doesn't wrap around at either end", () => {
    expect(swipeTarget('today', 80, 0)).toBeNull()
    expect(swipeTarget('projects', -80, 0)).toBeNull()
  })

  it('ignores short or mostly vertical moves, so scrolling never switches pages', () => {
    expect(swipeTarget('today', -59, 0)).toBeNull()
    expect(swipeTarget('today', -80, 60)).toBeNull()
  })

  it('leaves Frames and rules out of the order', () => {
    expect(swipeTarget('rules', -80, 0)).toBeNull()
    expect(swipeTarget('rules', 80, 0)).toBeNull()
  })
})
