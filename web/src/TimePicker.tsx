import { clockParts, clockText, durationParts, durationText, hourChoices, minuteChoices, type ClockParts } from './timeParts'

// Time pickers (web/DESIGN.md, "Time pickers"): native selects, which an iPhone opens as scroll wheels.

interface DurationProps {
  id?: string // on the hours select, so a field label points at it
  value: string // the form's text: "1h 30m", or empty for 0h 0m
  onChange: (text: string) => void
  step: number // the minutes step: the planner's slot size
  maxHours?: number
  label?: string // names the pair when no visible label does, like a subtask's "Essay estimate"
  invalid?: boolean
  describedBy?: string
  field?: string // data-field, so a failed save can focus it
  onBlur?: () => void
}

/** A length as an hours wheel (from 0) and a minutes wheel stepping by the slot size. */
export function DurationPicker({ id, value, onChange, step, maxHours = 99, label, invalid, describedBy, field, onBlur }: DurationProps) {
  const { hours, minutes } = durationParts(value)
  const className = invalid ? 'picker-select invalid' : 'picker-select'
  return (
    <span className="picker" role="group" aria-label={label}>
      <select
        id={id}
        className={className}
        aria-label={label ? `${label}, hours` : 'Hours'}
        aria-invalid={invalid ? true : undefined}
        aria-describedby={describedBy}
        data-field={field}
        value={hours}
        onChange={(e) => onChange(durationText(Number(e.target.value), minutes))}
        onBlur={onBlur}
      >
        {hourChoices(maxHours, hours).map((h) => (
          <option key={h} value={h}>
            {h} h
          </option>
        ))}
      </select>
      <select
        className={className}
        aria-label={label ? `${label}, minutes` : 'Minutes'}
        aria-invalid={invalid ? true : undefined}
        value={minutes}
        onChange={(e) => onChange(durationText(hours, Number(e.target.value)))}
        onBlur={onBlur}
      >
        {minuteChoices(step, minutes).map((m) => (
          <option key={m} value={m}>
            {m} min
          </option>
        ))}
      </select>
    </span>
  )
}

interface ClockProps {
  label: string // "Start time", "Due time": names the group and each wheel
  value: string // the form's "HH:MM" (24-hour), or empty when not set yet
  onChange: (text: string) => void
  step: number // the minutes step: the planner's slot size
  optional?: boolean // "--" stays in the hour wheel, and picking it clears the time
  invalid?: boolean
  describedBy?: string
  field?: string // data-field, so a failed save can focus it
  onBlur?: () => void
}

/** Before a time is set, picking any wheel starts from 12:00 am with that wheel changed. */
const UNSET: ClockParts = { hour: 12, minutes: 0, pm: false }

/** A clock time as an hour wheel (1 to 12), a minutes wheel stepping by the slot size, and AM or PM. */
export function ClockPicker({ label, value, onChange, step, optional, invalid, describedBy, field, onBlur }: ClockProps) {
  const parts = clockParts(value)
  const base = parts ?? UNSET
  const set = (patch: Partial<ClockParts>) => onChange(clockText({ ...base, ...patch }))
  const className = invalid ? 'picker-select invalid' : 'picker-select'
  const common = { className, 'aria-invalid': invalid ? true : undefined, onBlur }
  return (
    <span className="picker clock-picker" role="group" aria-label={label}>
      <select
        {...common}
        aria-label={`${label}, hour`}
        aria-describedby={describedBy}
        data-field={field}
        value={parts ? parts.hour : ''}
        onChange={(e) => (e.target.value === '' ? onChange('') : set({ hour: Number(e.target.value) }))}
      >
        {(!parts || optional) && <option value="">--</option>}
        {Array.from({ length: 12 }, (_, i) => i + 1).map((h) => (
          <option key={h} value={h}>
            {h}
          </option>
        ))}
      </select>
      <select
        {...common}
        aria-label={`${label}, minutes`}
        value={base.minutes}
        onChange={(e) => set({ minutes: Number(e.target.value) })}
      >
        {minuteChoices(step, base.minutes).map((m) => (
          <option key={m} value={m}>
            {String(m).padStart(2, '0')}
          </option>
        ))}
      </select>
      <select
        {...common}
        aria-label={`${label}, AM or PM`}
        value={base.pm ? 'pm' : 'am'}
        onChange={(e) => set({ pm: e.target.value === 'pm' })}
      >
        <option value="am">AM</option>
        <option value="pm">PM</option>
      </select>
    </span>
  )
}
