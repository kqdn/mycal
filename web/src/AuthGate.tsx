import { useEffect, useState } from 'react'
import type { Session } from '@supabase/supabase-js'
import type { Account } from './AccountSection'
import App from './App'
import { clearWeekCache } from './api'
import { deleteAccount, onSignedOut, signOut, supabase } from './auth'
import { turnOffNotifications } from './push'
import { SignIn } from './SignIn'

type Gate =
  | { status: 'checking' } // reading the saved session; shows nothing
  | { status: 'out'; notice: string | null }
  | { status: 'in'; userId: string; email: string | null }

const DELETED = 'Your account and everything in it were deleted.'

const signedIn = (session: Session): Gate => ({ status: 'in', userId: session.user.id, email: session.user.email ?? null })

/**
 * Signing in (web/DESIGN.md, "Signing in"): the sign-in screen while signed out, the app once signed in.
 * Sign out and deleting the account turn this device's notifications off (a 401 doesn't: an expired session
 * keeps them, and the next user to sign in replaces the subscription, push.ts syncNotifications).
 * Every way out (Sign out, deleting the account, a 401 from the API) clears the cached weeks, and unmounts
 * the app, which drops every form and draft it held, so nothing is left on the device for the next person.
 * The app is keyed by the user, so a different account never starts from another's state.
 */
export function AuthGate() {
  const [gate, setGate] = useState<Gate>(() => (supabase ? { status: 'checking' } : { status: 'out', notice: null }))

  useEffect(() => {
    if (!supabase) return
    // Fires once with the saved session (or none), then on every sign-in, sign-out and token renewal.
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      if (session) {
        setGate((current) => (current.status === 'in' && current.userId === session.user.id ? current : signedIn(session)))
      } else {
        clearWeekCache()
        setGate((current) => (current.status === 'out' ? current : { status: 'out', notice: null }))
      }
    })
    // The API refused the token (it expired for good, or the account was deleted elsewhere): show its sentence.
    onSignedOut((detail) => {
      clearWeekCache()
      setGate({ status: 'out', notice: detail })
      void signOut()
    })
    return () => {
      data.subscription.unsubscribe()
      onSignedOut(null)
    }
  }, [])

  if (gate.status === 'checking') return null
  if (gate.status === 'out') return <SignIn notice={gate.notice} />

  const account: Account = {
    userId: gate.userId,
    email: gate.email,
    signOut: async () => {
      await turnOffNotifications().catch(() => undefined) // while the token still works; the next person gets none
      clearWeekCache()
      await signOut()
      setGate({ status: 'out', notice: null })
    },
    deleteAccount: async () => {
      await deleteAccount() // throws, keeping the app up, if the server refused
      await turnOffNotifications({ tellServer: false }).catch(() => undefined) // the server deleted the row already
      clearWeekCache()
      await signOut()
      setGate({ status: 'out', notice: DELETED })
    },
  }
  return <App key={gate.userId} account={account} />
}
