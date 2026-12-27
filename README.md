# MyCal

A weekly planner for students. Add your tasks and deadlines, and MyCal plans your week around your calendar: a constraint solver (OR-Tools CP-SAT) places every flexible task in the time you have, re-plans when things change, and asks how each session went when it ends.

**Live:** https://mycal-8yr.pages.dev (sign in with Google; a new account starts with an empty week and weekday work hours, 9am to 6pm). On an iPhone, add it to the Home Screen to get check-in notifications.

![The week page with sample data](docs/screenshot.png)

## What it does

- **Fixed and flexible items.** A lecture is fixed at an exact time. A flexible item says how long it takes and roughly when ("any of these days", "before Friday 5pm"), and the solver picks the time.
- **Splits long work.** Multi-hour work is cut into sessions of a set maximum length, optionally on different days. A project's subtasks can be splittable, and then the solver picks how many sessions they get and how long each is.
- **Balances the week.** It keeps the fullest day as light as it can and spreads an item's sessions out.
- **Your own frames and rules.** Work frames (when flexible work may go), daily limits, preferred or avoided times of day, and rest days between sessions (say, for the gym), all edited on the Settings page.
- **Repeating items.** Weekly classes, and habits that repeat on set days or a number of times a week.
- **Preview before saving.** Every change (adding, editing, deleting, dragging, changing a rule) shows the new plan next to the old one, with Accept and Discard. Work that no longer fits is placed as far as it goes, and the rest is listed.
- **Drag to move.** A dragged block locks, and the solver plans the rest around it.
- **Check-ins.** When a session ends, a push notification asks Yes, Partly or No. A missed session follows its item's policy: reschedule, catch up, skip or ask. A check-in left unanswered for 4 hours counts as missed.
- **Today and projects.** A Today page with a daily progress bar. Projects with subtasks, a deadline and a progress bar each. Check off a session early, log time, or finish a whole subtask, with Undo, and move your next session into the time that frees up.

## Architecture

- **Solver** (`solver/src/mycal/`): a pure Python function. Items, blocks, work frames and constraints go in, placements come out. No database, HTTP or file access inside it.
- **API** (FastAPI): loads a user's data from Postgres, calls the solver, and stores the plan. It runs on one Fly.io machine, which also runs a job every minute that sends check-in notifications (Web Push) for sessions that just ended.
- **Accounts and data**: Supabase Auth (Google sign-in) and Supabase Postgres. The API checks each sign-in token against Supabase's public keys and connects as a database role that row-level security binds, so one user can't read another's rows even if a query forgets its user filter. Numbered SQL migrations, applied by hand with `mycal-migrate`.
- **Web** (React, TypeScript, Vite): an installable PWA on Cloudflare Pages, with a phone layout and a service worker for notifications.

## How the solver works

The solver is a pure function: items, blocks, work frames and constraints in, placements out. The default engine uses OR-Tools CP-SAT. A simpler backtracking engine sits behind the same `solve()` interface.

**Model.** Time is cut into slots (15 minutes by default). Each session of work gets an integer start variable whose domain is its allowed start slots, plus an interval variable, and one NoOverlap constraint covers all the intervals. Fixed events don't move, so instead of adding them as intervals, starts that would overlap them are removed from the domains up front.

**Day booleans.** Each session also gets one boolean per local day it could start on, with exactly one true, linked to the start through `OnlyEnforceIf`. These express "at most one session of this item per day" and daily limits, and keep the score linear.

**Score.** The objective has seven tiers, minimized in strict priority order:

1. Stability: sessions moved away from their current start
2. Spread: extra sessions of the same item on one day
3. Preferences: weighted soft rules (time preferences, rest days)
4. Earlier week: work goes in the earliest week with room
5. Fewer sessions: splittable work isn't cut into more pieces than it needs
6. Balance: the fullest day, as a share of its work-frame time
7. Earlier in the frame: sessions start early in their work frame

`tier_weights` gives each tier a weight greater than the most all lower tiers can add up to, plus the stopping slack. So no gain in a lower tier can make up for being worse in a higher one.

**Splittable work.** When some items are splittable, the solve runs in two stages: the first picks each one's session count and lengths without the lowest tier, and the second places those sessions with the full score.

**When it doesn't all fit.** A second, lexicographic search first finds the most work that fits, then places it with the ordinary score, so a change never just fails.

**Deterministic stopping.** CP-SAT runs with one worker and a fixed seed. It stops when it proves its plan is within a small gap of the best (`absolute_gap_limit`). Because of the weights, only tier 7 can come out worse, by a bounded number of slots. A deterministic work limit (`max_deterministic_time`) is the backstop. There is no wall-clock limit, so the same input and OR-Tools version (pinned in `uv.lock`) give the same plan on any machine.

The details are in the comments of [`solver/src/mycal/cp_sat.py`](solver/src/mycal/cp_sat.py), and the full spec is in [`docs/PRD.md`](docs/PRD.md).

## Stack

| Part | Choice |
| --- | --- |
| Solver | Python 3.12, OR-Tools CP-SAT, pytest, managed with uv |
| API | FastAPI, on Fly.io |
| Storage | Postgres 17 (Supabase) through psycopg, row-level security, numbered SQL migrations |
| Accounts | Supabase Auth, Google sign-in |
| Web | React, TypeScript, Vite, Vitest; an installable PWA with Web Push, on Cloudflare Pages |

## Run it locally

You need [uv](https://docs.astral.sh/uv/). Install it on Windows with `winget install --id=astral-sh.uv -e`, or on a Mac with `curl -LsSf https://astral.sh/uv/install.sh | sh`.

**The solver only (no database or sign-in).** From `solver/`:

```
uv sync
uv run mycal-demo examples/week.toml
```

This prints the plan for [`solver/examples/week.toml`](solver/examples/week.toml), a made-up week. Edit the file (its comments explain each field) and run it again to try your own.

**The whole app.** You also need Node.js, Postgres 17 and a Supabase project of your own (the free plan works) for sign-in. Your data stays in your local Postgres; Supabase only signs you in.

1. Postgres on port 5433. On a Mac: `brew install postgresql@17`, set `port = 5433` in `/opt/homebrew/var/postgresql@17/postgresql.conf`, then `brew services start postgresql@17` and `/opt/homebrew/opt/postgresql@17/bin/createdb -p 5433 mycal`.
2. Supabase: turn on the Google provider (Authentication, Sign In / Providers) and add `http://localhost:5173` to the redirect URLs (Authentication, URL Configuration).
3. Copy `solver/.env.example` to `solver/.env` and `web/.env.example` to `web/.env.local`, and fill in `SUPABASE_URL`, `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`. The rest can stay empty: without the VAPID settings the check-in job and notifications are off.
4. From `solver/`: `uv sync`, then `uv run mycal-migrate` (creates the tables and the `mycal_app` and `mycal_job` roles the API and job connect as), then `uv run mycal-api`.
5. From `web/`: `npm install`, then `npm run dev`, and open http://localhost:5173. Sign in.
6. Optional, sample data: find your user id in Supabase (Authentication, Users) and run `uv run mycal-import examples/week.toml --user <your user id>` from `solver/`. The sample week is November 16, 2026; the planner only places work after the current time, so move its dates forward to see flexible work placed.

## Tests

The solver and API tests need the local Postgres and a `mycal_test` database (`/opt/homebrew/opt/postgresql@17/bin/createdb -p 5433 mycal_test`). Each test runs in a transaction that is rolled back. From `solver/`:

```
uv run pytest
```

From `web/`:

```
npm test
npm run lint
npm run build
```

`npm run build` also type-checks.

## Status

Built in milestones, each usable before the next starts (see Milestones in the [PRD](docs/PRD.md)). All eleven are done:

1. Solver package
2. Read-only week view
3. Storage, adding and deleting items
4. Editing items
5. Work frames and rules in the app
6. Repeating items in the app
7. Check-ins and on-miss policies
8. Preview and accept re-plans
9. Drag to move
10. Today view and projects
11. Accounts, Postgres and hosting: Google sign-in, row-level security, deployed with real check-in notifications

Next: a public demo, so you can try MyCal on a sample week without an account.

## How I built it

I designed MyCal with Claude, starting with the [PRD](docs/PRD.md) and a prototype, and built it with Claude Code. [`CLAUDE.md`](CLAUDE.md) holds the rules every session follows, such as keeping the solver a pure function and storing every time in UTC, and [`web/DESIGN.md`](web/DESIGN.md) holds the design spec for the page.
