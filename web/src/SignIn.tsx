import { useState } from 'react'
import { signInWithGoogle, supabase } from './auth'
import { readCheckInLink, rememberCheckInLink } from './checkInLink'

/** The sign-in screen (web/DESIGN.md, "Signing in"): one card, one way in, Google. */
export function SignIn({ notice }: { notice: string | null }) {
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function start() {
    setStarting(true)
    setError(null)
    // A tapped notification's check-in survives the trip to Google (which returns to the bare page address).
    const link = readCheckInLink(window.location.search)
    if (link) rememberCheckInLink(link)
    try {
      await signInWithGoogle() // leaves the page for Google's on success
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Couldn't open Google's sign-in.")
      setStarting(false)
    }
  }

  return (
    <main className="sign-in">
      <div className="sign-in-card">
        <div className="title-block">
          <span className="eyebrow">MyCal</span>
          <h1 className="page-title">Sign in</h1>
        </div>
        <p className="sign-in-line">Your schedule on every device.</p>
        {supabase ? (
          <>
            {notice && (
              <p className="sign-in-notice" role="status">
                {notice}
              </p>
            )}
            <button type="button" className="secondary-button sign-in-button" disabled={starting} onClick={start}>
              {starting ? 'Opening Google...' : 'Continue with Google'}
            </button>
            {error && <p className="field-error">{error}</p>}
          </>
        ) : (
          <p className="field-error">
            Sign-in isn't set up: add VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY to web/.env.local.
          </p>
        )}
      </div>
    </main>
  )
}
