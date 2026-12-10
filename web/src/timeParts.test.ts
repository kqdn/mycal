import { describe, expect, it } from 'vitest'
import { clockParts, clockText, durationParts, durationText, hourChoices, minuteChoices } from './timeParts'

describe('minuteChoices', () => {
  it('steps by the slot size', () => {
    expect(minuteChoices(15, 0)).toEqual([0, 15, 30, 45])
    expect(minuteChoices(30, 30)).toEqual([0, 30])
  })

  it('keeps a value saved off the grid as an extra choice', () => {
    expect(minuteChoices(15, 10)).toEqual([0, 10, 15, 30, 45])
  })
})

describe('hourChoices', () => {
  it('runs from 0 to the most, keeping a larger saved value', () => {
    expect(hourChoices(3, 2)).toEqual([0, 1, 2, 3])
    expect(hourChoices(3, 5)).toEqual([0, 1, 2, 3, 5])
  })
})

describe('durationParts and durationText', () => {
  it('reads a length as hours and minutes', () => {
    expect(durationParts('1h 30m')).toEqual({ hours: 1, minutes: 30 })
    expect(durationParts('50m')).toEqual({ hours: 0, minutes: 50 })
    expect(durationParts('')).toEqual({ hours: 0, minutes: 0 })
  })

  it('writes it back, with 0h 0m as empty', () => {
    expect(durationText(1, 30)).toBe('1h 30m')
    expect(durationText(2, 0)).toBe('2h')
    expect(durationText(0, 0)).toBe('')
  })
})

describe('clockParts and clockText', () => {
  it('reads a 24-hour time as a 12-hour one', () => {
    expect(clockParts('14:30')).toEqual({ hour: 2, minutes: 30, pm: true })
    expect(clockParts('00:15')).toEqual({ hour: 12, minutes: 15, pm: false })
    expect(clockParts('12:00:00')).toEqual({ hour: 12, minutes: 0, pm: true })
    expect(clockParts('')).toBeNull()
  })

  it('writes it back as HH:MM', () => {
    expect(clockText({ hour: 2, minutes: 30, pm: true })).toBe('14:30')
    expect(clockText({ hour: 12, minutes: 15, pm: false })).toBe('00:15')
    expect(clockText({ hour: 12, minutes: 0, pm: true })).toBe('12:00')
    expect(clockText({ hour: 9, minutes: 10, pm: false })).toBe('09:10')
  })
})
