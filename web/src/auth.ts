// Signing in (Milestone 11d). Supabase handles Google sign-in and keeps the session; every API request
// carries the current access token and the browser's timezone, which a new account starts with. A 401 from
// the API signs the page out (AuthGate shows the sign-in screen with the server's sentence).

import { createClient, type SupabaseClient } from '@supabase/supabase-js'

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined
const publishableKey = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY as string | undefined

/** The Supabase client, or null when web/.env.local doesn't name a project. */
export const supabase: SupabaseClient | null = url && publishableKey ? createClient(url, publishableKey) : null

/** Where apiFetch gets the access token from. */
export type TokenSource = () => Promise<string | null>

/** The session's access token, asked for on every request: Supabase renews it first if it has expired
 * (say, after the laptop slept), so a request never goes out with a stale one. */
async function sessionToken(): Promise<string | null> {
  if (!supabase) return null
  const { data } = await supabase.auth.getSession()
  return data.session?.access_token ?? null
}

let tokenSource: TokenSource = sessionToken
let signedOut: ((detail: string | null) => void) | null = null

/** Use another token source (tests), or null for the session's. */
export function setTokenSource(source: TokenSource | null): void {
  tokenSource = source ?? sessionToken
}

/** What to do when the API refuses the token, given the server's sentence (AuthGate signs out). */
export function onSignedOut(handler: ((detail: string | null) => void) | null): void {
  signedOut = handler
}

/** The browser's IANA timezone, for a new account's settings. */
export function browserTimezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone
}

/**
 * Where an API path goes. Hosted, the API is on Fly and the page on Cloudflare Pages, so `VITE_API_URL`
 * (set when building for pages.dev) goes in front; locally it's empty and Vite forwards `/api` itself.
 */
export function apiUrl(path: string, base: string = import.meta.env.VITE_API_URL ?? ''): string {
  return base.replace(/\/+$/, '') + path
}

/** fetch() for the API (at apiUrl): adds the token and timezone, and signs out on a 401. */
export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const token = await tokenSource()
  const headers: Record<string, string> = {
    'X-Timezone': browserTimezone(),
    ...(init.headers as Record<string, string> | undefined),
  }
  if (token) headers.Authorization = `Bearer ${token}`
  const response = await fetch(apiUrl(input), { ...init, headers })
  if (response.status === 401 && signedOut) signedOut(await detailOf(response.clone()))
  return response
}

/** The server's `detail` sentence, if the response has one. */
async function detailOf(response: Response): Promise<string | null> {
  const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
  return typeof body?.detail === 'string' ? body.detail : null
}

/**
 * Options for Google's sign-in. `prompt: select_account` makes Google show its account picker every time, so
 * signing in after a sign-out can pick another account instead of going straight back as the last one.
 */
export function googleSignInOptions(location: { origin: string; pathname: string }) {
  return {
    redirectTo: location.origin + location.pathname,
    queryParams: { prompt: 'select_account' },
  }
}

/** Go to Google's sign-in; Supabase brings the browser back here signed in. */
export async function signInWithGoogle(): Promise<void> {
  if (!supabase) return
  const { error } = await supabase.auth.signInWithOAuth({
    provider: 'google',
    options: googleSignInOptions(window.location),
  })
  if (error) throw error
}

/** Sign this device out. Local scope: it needs no server, so it works offline and after the login is gone. */
export async function signOut(): Promise<void> {
  if (supabase) await supabase.auth.signOut({ scope: 'local' })
}

/** Delete the account and everything in it (DELETE /api/account). Throws with the server's sentence if
 * it refuses (a 502 when Supabase couldn't delete the login; nothing was removed then). */
export async function deleteAccount(): Promise<void> {
  const response = await apiFetch('/api/account', { method: 'DELETE' })
  if (response.ok || response.status === 401) return // 401: already gone, and apiFetch has signed out
  throw new Error((await detailOf(response)) ?? `The server answered ${response.status}.`)
}
