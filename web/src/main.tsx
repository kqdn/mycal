import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './tokens.css'
import './index.css'
import { AuthGate } from './AuthGate'
import { listenForOpen } from './push'

listenForOpen()

// iOS's back swipe can show a page from memory as it was, such as the sign-in screen from before going to
// Google, still looking signed out. A page restored that way (persisted) is reloaded, so it shows the app
// as it is now.
window.addEventListener('pageshow', (event) => {
  if (event.persisted) window.location.reload()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthGate />
  </StrictMode>,
)
