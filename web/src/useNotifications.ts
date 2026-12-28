import { useCallback, useEffect, useState } from 'react'
import {
  bannerDismissed,
  currentSubscription,
  dismissBanner,
  isStandalone,
  pushSupported,
  syncNotifications,
  turnOffNotifications,
  turnOnNotifications,
  VAPID_PUBLIC_KEY,
} from './push'

/** Where this device stands on check-in notifications (web/DESIGN.md, "Notifications"). */
export type NotificationStatus =
  | 'checking' // asking the browser
  | 'unsupported' // no Web Push here: on an iPhone, not opened from the Home Screen
  | 'unavailable' // this build has no VAPID key
  | 'blocked' // the user refused permission; only the device's settings can undo it
  | 'off'
  | 'on'

export interface Notifications {
  status: NotificationStatus
  busy: boolean
  error: string | null
  bannerShown: boolean // the installed app, notifications off, and not dismissed with Not now
  turnOn: () => Promise<void>
  turnOff: () => Promise<void>
  notNow: () => void
}

function message(failure: unknown): string {
  return failure instanceof Error ? failure.message : "Couldn't change notifications."
}

async function readStatus(): Promise<NotificationStatus> {
  if (!pushSupported()) return 'unsupported'
  if (VAPID_PUBLIC_KEY === null) return 'unavailable'
  if (Notification.permission === 'denied') return 'blocked'
  if (Notification.permission !== 'granted') return 'off'
  return (await currentSubscription()) ? 'on' : 'off'
}

/**
 * This device's notifications for `userId`, shared by the banner and Settings (one instance, in App). On start
 * it brings the subscription in line with the user first (push.ts, syncNotifications), then reads the status.
 */
export function useNotifications(userId: string): Notifications {
  const [status, setStatus] = useState<NotificationStatus>('checking')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dismissed, setDismissed] = useState(bannerDismissed)

  useEffect(() => {
    let live = true
    const settle = () => readStatus().then((next) => live && setStatus(next))
    const start = pushSupported() && VAPID_PUBLIC_KEY !== null ? syncNotifications(userId) : Promise.resolve()
    start
      .catch((failure: unknown) => live && setError(message(failure)))
      .then(settle)
      .catch(() => live && setStatus('off'))
    return () => {
      live = false
    }
  }, [userId])

  const change = useCallback(async (action: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (failure) {
      setError(message(failure))
    }
    setStatus(await readStatus().catch((): NotificationStatus => 'off'))
    setBusy(false)
  }, [])

  return {
    status,
    busy,
    error,
    bannerShown: isStandalone() && status === 'off' && !dismissed,
    turnOn: () => change(() => turnOnNotifications(userId)),
    turnOff: () => change(() => turnOffNotifications()),
    notNow: () => {
      dismissBanner()
      setDismissed(true)
    },
  }
}
