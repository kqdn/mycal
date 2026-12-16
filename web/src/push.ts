// Web Push: check-in notifications (Milestone 11 step a, the spike, then step e). The browser's subscription is
// saved to the API for the signed-in user, which sends to it when a session ends.

import { apiFetch } from './auth'
import { CHECK_IN_LINK_EVENT, readCheckInLink } from './checkInLink'

/** The VAPID public key from VITE_VAPID_PUBLIC_KEY (web/.env.local, see web/.env.example), or null if unset. */
export const VAPID_PUBLIC_KEY: string | null = import.meta.env.VITE_VAPID_PUBLIC_KEY || null

/** Whether the page runs as the installed app (opened from the Home Screen), not in a browser tab. */
export function isStandalone(): boolean {
  const iosStandalone = (navigator as Navigator & { standalone?: boolean }).standalone === true
  return window.matchMedia('(display-mode: standalone)').matches || iosStandalone
}

/** Whether this browser can do Web Push at all (iOS only inside an installed app, 16.4 or later). */
export function pushSupported(): boolean {
  return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
}

/** Register the service worker (push and notificationclick only). Safe to call more than once. */
export function registerServiceWorker(): Promise<ServiceWorkerRegistration> {
  return navigator.serviceWorker.register('/sw.js')
}

/**
 * Go where a tapped notification points: the service worker sends { type: 'open', url } to an already open app.
 * A check-in link opens in place (App listens for CHECK_IN_LINK_EVENT), with no reload; anything else loads.
 */
export function listenForOpen(): void {
  if (!('serviceWorker' in navigator)) return
  navigator.serviceWorker.addEventListener('message', (event: MessageEvent) => {
    const data = event.data as { type?: string; url?: string } | null
    if (data?.type !== 'open' || typeof data.url !== 'string') return
    const target = new URL(data.url, window.location.origin)
    if (target.origin !== window.location.origin) return
    const link = readCheckInLink(target.search)
    if (link) window.dispatchEvent(new CustomEvent(CHECK_IN_LINK_EVENT, { detail: link }))
    else if (target.href !== window.location.href) window.location.assign(target.href)
  })
}

/** A shown notification, as closeSettledNotifications needs it. */
export interface ShownNotification {
  tag: string
  close(): void
}

/** The check-in notifications this app is showing, or none where there's no service worker. */
async function shownNotifications(): Promise<ShownNotification[]> {
  if (!('serviceWorker' in navigator)) return []
  const registration = await navigator.serviceWorker.getRegistration()
  return registration ? registration.getNotifications() : []
}

const CHECK_IN_TAG = 'check-in-' // the job's tag: check-in-<session id> (solver/src/mycal/job.py)

/**
 * Close the check-in notifications whose session no longer waits for an answer (Part B): answered here or
 * on another device, or settled by a check-off (its subtask finished, say). `waiting` is the ids of the
 * sessions the check-in list still has. Returns how many it closed. Never throws.
 */
export async function closeSettledNotifications(
  waiting: Set<string>,
  shown: () => Promise<ShownNotification[]> = shownNotifications,
): Promise<number> {
  try {
    const settled = (await shown()).filter((n) => n.tag.startsWith(CHECK_IN_TAG) && !waiting.has(n.tag.slice(CHECK_IN_TAG.length)))
    settled.forEach((n) => n.close())
    return settled.length
  } catch {
    return 0
  }
}

/** The current push subscription, or null. */
export async function currentSubscription(): Promise<PushSubscription | null> {
  const registration = await registerServiceWorker()
  return registration.pushManager.getSubscription()
}

/**
 * Ask for permission and subscribe. Call it from a tap: iOS only shows the permission prompt for one.
 * Throws with a readable message if permission is refused or the key is missing.
 */
export async function subscribe(): Promise<PushSubscription> {
  if (VAPID_PUBLIC_KEY === null) throw new Error('VITE_VAPID_PUBLIC_KEY is not set in this build.')
  const permission = await Notification.requestPermission()
  if (permission !== 'granted') throw new Error(`Notifications are ${permission}. Turn them on in Settings, MyCal.`)
  const registration = await registerServiceWorker()
  await navigator.serviceWorker.ready
  return registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: base64UrlToBytes(VAPID_PUBLIC_KEY),
  })
}

// localStorage keys: the user this device's subscription was saved for, and "Not now" on the banner.
const SAVED_FOR = 'mycal.push.savedFor'
const NOT_NOW = 'mycal.push.notNow'

/** The part of localStorage these functions use, so tests can pass a stand-in. */
export type KeyValue = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

function storage(): KeyValue | null {
  try {
    return window.localStorage
  } catch {
    return null // private browsing on some browsers, or no window in tests
  }
}

/** What the API's PUT /api/push-subscription takes: the endpoint and its two keys. */
export function subscriptionBody(subscription: PushSubscriptionJSON): { endpoint: string; keys: { p256dh: string; auth: string } } {
  const { endpoint, keys } = subscription
  if (!endpoint || !keys?.p256dh || !keys.auth) throw new Error("This browser's subscription has no keys.")
  return { endpoint, keys: { p256dh: keys.p256dh, auth: keys.auth } }
}

/** The server's `detail` sentence, or a stand-in with the status. */
async function refusal(response: Response): Promise<Error> {
  const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
  return new Error(typeof body?.detail === 'string' ? body.detail : `The server answered ${response.status}.`)
}

/** Save `subscription` for `userId` on the server, and remember who it was saved for. */
export async function saveSubscription(subscription: PushSubscriptionJSON, userId: string, kv = storage()): Promise<void> {
  const response = await apiFetch('/api/push-subscription', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(subscriptionBody(subscription)),
  })
  if (!response.ok) throw await refusal(response)
  kv?.setItem(SAVED_FOR, userId)
}

/** Ask the server to stop sending to `endpoint`. Best effort: unsubscribing in the browser stops it anyway. */
export async function forgetEndpoint(endpoint: string): Promise<void> {
  try {
    await apiFetch('/api/push-subscription', {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ endpoint }),
    })
  } catch {
    // offline: the push service drops the unsubscribed endpoint, and the server deletes it on the 410
  }
}

/** Turn notifications on for `userId` from a tap: permission, a subscription, and saving it. */
export async function turnOnNotifications(userId: string): Promise<void> {
  const subscription = await subscribe()
  await saveSubscription(subscription.toJSON(), userId)
}

/**
 * Turn notifications off on this device: forget the endpoint on the server (while still signed in), then
 * unsubscribe in the browser, which kills the endpoint at the push service. Sign out calls it too; Delete
 * account passes tellServer false, since the server already deleted the row with the account.
 */
export async function turnOffNotifications({ tellServer = true } = {}, kv = storage()): Promise<void> {
  kv?.removeItem(SAVED_FOR)
  if (!pushSupported()) return
  const subscription = await currentSubscription().catch(() => null)
  if (!subscription) return
  if (tellServer) await forgetEndpoint(subscription.endpoint)
  await subscription.unsubscribe().catch(() => false)
}

/** What signing in does about this device's subscription (see syncNotifications). */
export type SyncStep = 'nothing' | 'save again' | 'replace'

/**
 * On sign-in, with notifications allowed: a subscription saved for this user is saved again (keys can change);
 * one saved for someone else, or never saved, is replaced by a fresh one for this user, so a device never sends
 * one account's check-ins to another. A 401 doesn't unsubscribe, so an expired session keeps its notifications.
 */
export function syncStep(state: { allowed: boolean; subscribed: boolean; savedFor: string | null; userId: string }): SyncStep {
  if (!state.allowed || !state.subscribed) return 'nothing'
  return state.savedFor === state.userId ? 'save again' : 'replace'
}

/** Bring this device's subscription in line with the signed-in user (syncStep). Never prompts. */
export async function syncNotifications(userId: string, kv = storage()): Promise<void> {
  if (!pushSupported()) return
  const subscription = await currentSubscription()
  const step = syncStep({
    allowed: Notification.permission === 'granted',
    subscribed: subscription !== null,
    savedFor: kv?.getItem(SAVED_FOR) ?? null,
    userId,
  })
  if (step === 'nothing' || subscription === null) return
  if (step === 'save again') {
    await saveSubscription(subscription.toJSON(), userId, kv)
    return
  }
  kv?.removeItem(SAVED_FOR)
  await subscription.unsubscribe()
  await saveSubscription((await subscribe()).toJSON(), userId, kv)
}

/** Whether "Not now" hid the notifications banner on this device. */
export function bannerDismissed(kv = storage()): boolean {
  return kv?.getItem(NOT_NOW) === '1'
}

/** Hide the notifications banner on this device (Settings can still turn notifications on). */
export function dismissBanner(kv = storage()): void {
  kv?.setItem(NOT_NOW, '1')
}

/** Decode base64url (the VAPID key's format) into bytes. */
export function base64UrlToBytes(text: string): Uint8Array<ArrayBuffer> {
  const base64 = (text + '='.repeat((4 - (text.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(base64)
  const bytes = new Uint8Array(new ArrayBuffer(binary.length))
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return bytes
}
