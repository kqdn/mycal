import { useEffect, useRef, useState } from 'react'

/** The signed-in account, and the ways out of it (AuthGate). */
export interface Account {
  userId: string
  email: string | null
  signOut: () => Promise<void>
  deleteAccount: () => Promise<void> // throws with the server's sentence if it refuses
}

/**
 * The Account group on Settings (web/DESIGN.md, "Signing in"): who is signed in, Sign out, and Delete account,
 * which swaps in place for a confirm row like the other deletes. On success AuthGate shows the sign-in screen.
 */
export function AccountSection({ account }: { account: Account }) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState<'signOut' | 'delete' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const cancel = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (confirming) cancel.current?.focus()
  }, [confirming])

  async function leave() {
    setBusy('signOut')
    try {
      await account.signOut()
    } catch {
      setBusy(null)
    }
  }

  async function remove() {
    setBusy('delete')
    setError(null)
    try {
      await account.deleteAccount()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Can't reach the planner.")
      setBusy(null)
    }
  }

  return (
    <>
      <h2 className="settings-heading" id="account-label">
        Account
      </h2>
      <section aria-labelledby="account-label" className="list-card account-card">
        <p className="account-who">
          Signed in as <strong>{account.email ?? 'your Google account'}</strong>
        </p>
        <div>
          <button type="button" className="secondary-button" disabled={busy !== null} onClick={leave}>
            {busy === 'signOut' ? 'Signing out...' : 'Sign out'}
          </button>
        </div>
        <div className="dialog-delete">
          {!confirming ? (
            <button type="button" className="secondary-button danger" disabled={busy !== null} onClick={() => setConfirming(true)}>
              Delete account
            </button>
          ) : (
            <div className="popover-confirm">
              <div>
                <p className="confirm-question">Delete your account and everything in it?</p>
                <p className="confirm-detail">This can't be undone.</p>
              </div>
              <div className="popover-actions">
                <button
                  ref={cancel}
                  type="button"
                  className="secondary-button"
                  disabled={busy !== null}
                  onClick={() => {
                    setConfirming(false)
                    setError(null)
                  }}
                >
                  Cancel
                </button>
                <button type="button" className="secondary-button danger" disabled={busy !== null} onClick={remove}>
                  {busy === 'delete' ? 'Deleting...' : 'Delete'}
                </button>
              </div>
              {error && <p className="field-error">{error}</p>}
            </div>
          )}
        </div>
      </section>
    </>
  )
}
