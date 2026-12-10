// Web Push for the installed app (Milestone 11 step a, the notifications spike).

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

/** Go where a tapped notification points: the service worker sends { type: 'open', url } to an already open app. */
export function listenForOpen(): void {
  if (!('serviceWorker' in navigator)) return
  navigator.serviceWorker.addEventListener('message', (event: MessageEvent) => {
    const data = event.data as { type?: string; url?: string } | null
    if (data?.type !== 'open' || typeof data.url !== 'string') return
    const target = new URL(data.url, window.location.origin)
    if (target.origin === window.location.origin && target.href !== window.location.href) window.location.assign(target.href)
  })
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

/** Decode base64url (the VAPID key's format) into bytes. */
export function base64UrlToBytes(text: string): Uint8Array<ArrayBuffer> {
  const base64 = (text + '='.repeat((4 - (text.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(base64)
  const bytes = new Uint8Array(new ArrayBuffer(binary.length))
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return bytes
}
