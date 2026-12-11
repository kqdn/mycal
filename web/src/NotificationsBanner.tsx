import type { Notifications } from './useNotifications'

/**
 * The notifications banner (web/DESIGN.md, "Notifications"): in the installed app, while notifications are off,
 * until turned on or hidden with Not now. Settings can turn them on later.
 */
export function NotificationsBanner({ notifications }: { notifications: Notifications }) {
  if (!notifications.bannerShown) return null
  const { busy, error, turnOn, notNow } = notifications
  return (
    <section className="banner notifications-banner" aria-labelledby="notifications-banner-title">
      <div className="notifications-banner-text">
        <p className="banner-title" id="notifications-banner-title">
          Check-in notifications
        </p>
        <p className="banner-body">{error ?? 'Get a notification when a session ends, so you can check in.'}</p>
      </div>
      <div className="notifications-banner-actions">
        <button type="button" className="secondary-button" disabled={busy} onClick={notNow}>
          Not now
        </button>
        <button type="button" className="primary-button" disabled={busy} onClick={() => void turnOn()}>
          {busy ? 'Turning on...' : error ? 'Try again' : 'Enable notifications'}
        </button>
      </div>
    </section>
  )
}
