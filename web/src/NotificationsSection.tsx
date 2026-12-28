import type { NotificationStatus, Notifications } from './useNotifications'

const LINES: Record<NotificationStatus, string> = {
  checking: 'Checking this device...',
  unsupported: 'Add MyCal to your Home Screen to get notifications.',
  unavailable: "Notifications aren't set up in this version of MyCal.",
  blocked: 'Notifications are blocked for MyCal. Allow them in your device settings, then come back.',
  off: 'Off for this device. Turn them on to get a notification when a session ends.',
  on: 'On for this device: you get a notification when a session ends.',
}

/**
 * The Notifications group on Settings (web/DESIGN.md, "Notifications"), after Account: this device's state,
 * with Turn on or Turn off where push works.
 */
export function NotificationsSection({ notifications }: { notifications: Notifications }) {
  const { status, busy, error, turnOn, turnOff } = notifications
  return (
    <>
      <h2 className="settings-heading" id="notifications-label">
        Notifications
      </h2>
      <section aria-labelledby="notifications-label" className="list-card account-card">
        <p className="account-who">{LINES[status]}</p>
        {(status === 'on' || status === 'off') && (
          <div>
            <button
              type="button"
              className="secondary-button"
              disabled={busy}
              onClick={() => void (status === 'on' ? turnOff() : turnOn())}
            >
              {busy ? (status === 'on' ? 'Turning off...' : 'Turning on...') : status === 'on' ? 'Turn off' : 'Turn on'}
            </button>
          </div>
        )}
        {error && <p className="field-error">{error}</p>}
      </section>
    </>
  )
}
