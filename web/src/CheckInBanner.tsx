import type { CheckIn } from './api'
import { bannerTitle } from './checkIn'
import { whenLine } from './itemDetails'

/**
 * The orange list of sessions waiting for a check-in, on the Week and Today pages (web/DESIGN.md, "Check-ins").
 * `blocked` says why Check in can't be used right now (a new plan waits), or is null.
 */
export function CheckInBanner({
  checkIns,
  timezone,
  blocked,
  onCheckIn,
}: {
  checkIns: CheckIn[]
  timezone: string
  blocked: string | null
  onCheckIn: (checkIn: CheckIn) => void
}) {
  if (checkIns.length === 0) return null
  return (
    <section className="banner check-in-banner" aria-labelledby="check-in-banner-title">
      <p className="banner-title" id="check-in-banner-title">
        {bannerTitle(checkIns.length)}
      </p>
      <ul className="check-in-list">
        {checkIns.map((checkIn) => (
          <li key={checkIn.block_id} className="check-in-row">
            {/* The whole row opens the check-in; the Check in button is the one keyboards and screen readers use. */}
            <button
              type="button"
              className="card-hit"
              aria-hidden="true"
              tabIndex={-1}
              disabled={blocked !== null}
              title={blocked ?? undefined}
              onClick={() => onCheckIn(checkIn)}
            />
            <div className="row-text">
              <span className="row-title">{checkIn.title}</span>
              <span className="row-sub">
                {whenLine(checkIn, timezone)}
                {checkIn.status !== 'planned' && ' · Waiting for your choice'}
              </span>
            </div>
            <button
              type="button"
              className="secondary-button check-in-button"
              disabled={blocked !== null}
              title={blocked ?? undefined}
              onClick={() => onCheckIn(checkIn)}
            >
              Check in
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
