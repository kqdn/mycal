# mycal (Smart Scheduler)

A personal planner. I describe items (durations, windows, deadlines, subtasks), a constraint solver places them on my week, and progress bars make finishing things feel good. Solo use only for now.

Full spec: `docs/PRD.md`. Read it before changing the data model or the solver.

## Current milestone

Milestone 11 (accounts, Postgres and hosting), step e: deploy and real check-in notifications. Steps a (notifications spike), b (process state into the database), c (the Postgres store) and d (users with Supabase Auth and row-level security) are done, and my data is claimed for my account. Step e is built in this order: push subscriptions (done), the every-minute check-in job (done), opening a check-in from a notification (done), the hosted-database settings (done), then the deploy to Fly.io. The deploy isn't done until I've subscribed on my phone (the installed pages.dev app, signed in, Settings, Notifications, Turn on) and received one real check-in notification from the hosted job, and tapping it opened that check-in; and, signed out on the phone, tapping one still opened the check-in after signing in (sign-in from the installed app may bounce through Safari, which doesn't share storage with it, so the kept link could be lost). Before the deploy the phone can't subscribe, since the installed app talks to pages.dev, which has no API yet, and Safari at `http://<mac-ip>:5173` isn't a secure context. The five steps (a to e) are under Milestones in `docs/PRD.md`; build them in order.

Milestones 1 (solver package), 2 (read-only week view), 3 (storage, adding and deleting items), 4 (editing items), 5 (work frames and rules in the app), 6 (recurrence in the app), 7 (check-ins and on-miss policies), 8 (preview and accept re-plans: every change shows a new plan with Accept and Discard, except check-in Yes and Skip, which save right away), 9 (drag to move: a dragged block locks, and "+15 min" on a session still in progress) and 10 (a Today tab with a daily bar and circles that mark sessions done; projects with subtasks and a bar each; Back to edit from a new plan) are done, and so are keyboard shortcuts and click to add (an empty slot opens the New item dialog), both specced in `web/DESIGN.md`. The backtracking and CP-SAT engines both sit behind the same `solve()` interface, and the API calls `solve()` like any other caller. The full milestone order is in `docs/PRD.md` under Milestones.

## Stack

| Part | Choice | Folder |
| --- | --- | --- |
| Solver | Python 3.12, OR-Tools CP-SAT, pytest; FastAPI API | `solver/` |
| Frontend | React + TypeScript + Vite, installable PWA (PWA install later) | `web/` |
| Storage | Postgres 17 through psycopg (local now, Supabase from Milestone 11 step d); numbered SQL migrations in `solver/src/mycal/migrations/` | `solver/src/mycal/store.py` |

Python dependencies are managed with uv. Ask me before adding any new dependency.

## Commands

Run Python commands from `solver/` and web commands from `web/`. Keep this section up to date when commands are added or change.

**Solver and API** (`solver/`)

- One-time setup (installs uv). Windows: `winget install --id=astral-sh.uv -e`. Mac: `curl -LsSf https://astral.sh/uv/install.sh | sh`
- Install dependencies (also downloads Python 3.12 if needed): `uv sync`
- Run tests: `uv run pytest`. They need the local Postgres running and a `mycal_test` database on it (each test runs in a transaction that is rolled back; `MYCAL_TEST_DATABASE_URL` points elsewhere)
- Local Postgres 17 (Homebrew, port 5433, so it stays apart from the Postgres 14 on 5432): `brew services start postgresql@17`. Its tools aren't on PATH: `/opt/homebrew/opt/postgresql@17/bin/psql -p 5433 mycal`. Create a database: `/opt/homebrew/opt/postgresql@17/bin/createdb -p 5433 <name>`
- Add a dependency (after I approve): `uv add <package>`; dev-only: `uv add --dev <package>`
- Demo schedule (sample week): `uv run mycal-demo examples/week.toml`
- Demo schedule (my real week, gitignored): `uv run mycal-demo weeks/<week-start>.toml`
- Week API on http://127.0.0.1:8000 (serves weeks from the database, reloads on code changes): `uv run mycal-api`. Every request needs a Supabase access token; the API reads `SUPABASE_URL` (and `SUPABASE_SERVICE_ROLE_KEY`, for deleting accounts) from `solver/.env`, gitignored (see `solver/.env.example`). It connects as `mycal_app` (`MYCAL_DATABASE_URL`, by default `postgresql://mycal_app@localhost:5433/mycal`), a role row-level security binds. It never migrates: at startup it refuses to serve if the database is missing a migration, or has one the code doesn't (after a rollback), and names them.
- The hosted API (Fly.io, Milestone 11e): `solver/Dockerfile` runs `mycal-serve` (every address on `$PORT`, one worker, no reloading; settings only from the environment). Deploy from `solver/` with `fly deploy` (`solver/fly.toml`: region `iad`, one always-on `shared-cpu-1x` machine with 512 MB). Secrets go in with `fly secrets import` (it reads `NAME=value` lines from what's pasted, so they stay out of shell history), never in `fly.toml`: `MYCAL_DATABASE_URL`, `MYCAL_JOB_DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` and `MYCAL_WEB_ORIGINS` (the pages.dev origin, for CORS; see `solver/.env.example`)
- Apply migrations, as the tables' owner: `uv run mycal-migrate` (`MYCAL_ADMIN_DATABASE_URL`, by default `postgresql://localhost:5433/mycal`; another database: `--database-url <url>`). The only thing outside the tests that migrates; `mycal-import` and `scripts/claim_data.py` check the schema the same way the API does. Another database, in PowerShell: `$env:MYCAL_DATABASE_URL = "<url>"; uv run mycal-api`; on a Mac: `MYCAL_DATABASE_URL=<url> uv run mycal-api`
- The check-in job (Milestone 11e): every minute it notifies sessions that ended in the last 15 minutes, counts check-ins left 4 hours as unanswered, and deletes the Supabase login of any deleted account still waiting for it (Delete account deletes the data first and leaves the login to the job when Supabase fails; that needs `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` where the job runs). It runs on a thread in `uv run mycal-api` when `MYCAL_JOB_DATABASE_URL` (the database as `mycal_job`, locally `postgresql://mycal_job@localhost:5433/mycal`) and `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` are set in `solver/.env` (print the VAPID lines with `uv run python scripts/send_push.py env`; secret). One tick by hand: `uv run mycal-job --once`. Trying a real notification before the deploy (the phone can't subscribe yet): on the Mac in Chrome at http://localhost:5173 (a secure context), Settings, Notifications, Turn on; with the job on, add a checkable session ending a minute from now. Or skip the job: Chrome DevTools, Application, Service workers, Push, with a payload like `{"title": "Check in: Test", "body": "Ended 9:55am.", "url": "/?check-in=<block id>&week=<its Monday>", "tag": "check-in-<block id>"}`. http://127.0.0.1:8000/health (no sign-in) shows whether it runs and its last finished tick, and how many solves since startup needed a solver fallback (`solver.work_limit_fallbacks` above 0 means a re-plan ran out of work budget; `stage_b_fallbacks` above 0 is a bug)
- Import a week file into the database for a user (another database: `--database-url` or `MYCAL_DATABASE_URL`): `uv run mycal-import weeks/<week-start>.toml --user <user-id>` (the Supabase user id). Each new file adds to the database; to import a changed file again, add `--replace`, which replaces only that file's items, series and constraints (things added in the app stay). A series already stored under the same title (from another file or the app) is kept, not added again. Only the first import into an empty database sets the timezone, slot size and work frames; later imports keep the ones already there (edit them in the app)
- Claim the rows from before users for an account, once, after its first sign-in (the user id is in Supabase under Authentication > Users; another database: `--database-url`, as the tables' owner): `uv run python scripts/claim_data.py <user-id>`. All or nothing; refuses an account that already has items
- Copy an account's rows to another database, as the tables' owner on both (Milestone 11e: the Mac's `mycal` to Supabase, once; passwords in `PGPASSWORD` or `~/.pgpass`, never in the URLs): `uv run python scripts/copy_user.py <user-id> --to <url> [--from <url>] [--replace]`. All or nothing; it replaces the account's rows on the target (with items there, only with `--replace`), keeps the target's state row, drops a waiting proposal there, and rolls back if the row counts differ. Push subscriptions and notification marks aren't copied. After the copy, Supabase holds my real data; the Mac's `mycal` is for development
- A week is planned the first time it's viewed and the plan is stored. Importing a file clears every week's plan, so weeks re-plan when next viewed
- Test push (Milestone 11 step a). VAPID keys, once: `uv run python scripts/send_push.py init --subject mailto:<email>` (keys and subject stay in `data/`, gitignored). Public key for `web/.env.local`: `uv run python scripts/send_push.py public-key`. Send: `uv run python scripts/send_push.py send <subscription.json>` (`-` reads stdin). The installed app now saves its subscription in the `push_subscriptions` table instead of showing it; write a row's `endpoint`, `p256dh` and `auth` as `{"endpoint": ..., "keys": {"p256dh": ..., "auth": ...}}`

**Web** (`web/`)

- Install dependencies (needs Node.js): `npm install`
- Signing in (Milestone 11 step d): every page needs a Supabase sign-in. Put `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` in `web/.env.local` (see `web/.env.example`), and start the API with `solver/.env` filled in (above), or the page shows "Sign-in isn't set up" or every request gets 401
- Week page (start the API first): `npm run dev`, then open http://localhost:5173/?week=<week-start>. Without `?week=` it shows this week. Today: http://localhost:5173/?view=today. Projects: http://localhost:5173/?view=projects. Settings (work frames and rules): http://localhost:5173/?view=settings
- Check the phone layout on an iPhone on the same Wi-Fi: `npm run dev -- --host` (the API stays on 127.0.0.1 behind the Vite proxy), then open `http://<mac-ip>:5173` in Safari. The Mac's address: `ipconfig getifaddr en0`. Add it to the Home Screen to see the safe areas and status bar as the installed app does (push doesn't work there: it isn't HTTPS)
- Run tests: `npm test`
- Type-check and build: `npm run build`
- Lint: `npm run lint`
- Deploy to Cloudflare Pages (needs `web/.env.local` with `VITE_VAPID_PUBLIC_KEY` and the two Supabase settings, see `web/.env.example`; log in once with `npx wrangler login`): build with the hosted API's address given only to the build, `VITE_API_URL=https://mycal-api.fly.dev npm run build` (kept out of `web/.env.local`, so `npm run dev` still uses the local API, where Vite forwards `/api`), then `npx wrangler pages deploy dist --project-name mycal --branch main --commit-dirty=true`. It serves https://mycal-8yr.pages.dev. Always pass `--branch main`: other branches deploy to preview addresses, a different origin, where push subscriptions don't carry over. Never let wrangler set up Workers: it rewrites package.json and vite.config.ts and adds packages
- Add a package (after I approve): `npm install <package>`; dev-only: `npm install --save-dev <package>`

## Rules that must not break

These come from the PRD's "get right now" list. If a change would break one, stop and tell me instead.

1. The solver is a pure function. It takes items, blocks, work frames and constraints and returns placements. No database, HTTP, file I/O or UI code inside it. The core modules (`solve`, `problem`, `backtracking`, `cp_sat`, `model`, `windows`, `presets`, `recurrence`, `settings`) never import `api.py`, `demo.py` or `store.py`. Those are callers: they read files, serve HTTP, talk to the database and call `solve()`, never the other way round.
2. Items and Blocks are separate. An Item is the what; a Block is one calendar slot for it, and an item has zero, one or many. There are no separate event and task types.
3. Every entity has a UUID. Never use list positions as identity.
4. Exact moments in time (block start/end, windows, deadlines, completed_at) are timezone-aware UTC. Repeating times of day (WorkFrame start/end) are stored as local time plus an IANA timezone name and turned into UTC windows when presets are compiled.
5. Slot size is one setting (default 15 minutes). Never hardcode 15.
6. Flexibility presets compile to `windows[]`. The solver reads only windows, never the preset.
7. Locked blocks (placed by hand) are treated as pinned by the solver.
8. Blocks keep completion history (`completed_at`, `actual_min`) from day one.
9. The solver is deterministic: same input and same OR-Tools version (pinned in `uv.lock`) give the same plan. CP-SAT runs with one worker and a fixed seed and stops on a gap limit or a deterministic work limit, never on wall-clock time.

## Code style

- Concise and readable over clever. Small functions, type hints everywhere, dataclasses for the model.
- Solver tests use small hand-built weeks and check that the hard constraints hold (inside windows, no overlap, deadlines met, dependencies respected). Only assert exact slot positions when a case has one valid answer.
- Never use em dashes in code, comments, docs or commit messages.
- Read an item's remaining work through `effective_item` (`solver/src/mycal/planner.py`), never `item.estimate_min` directly. An "every one of these days" item's stored estimate is out of date once a day passes.
- The web UI follows `web/DESIGN.md`: use only `web/src/tokens.css` variables, no raw hex, no shadows.

## Working in this repo

- Read files with the Read tool. There is no Grep tool here, so search with shell `grep` on absolute paths. Write each absolute path out in full every time; never put a path in a shell variable (`f=...; grep $f`), so the read block can check it.
- Never start Bash commands with cd; use absolute paths (`npm --prefix /Users/kaden/code/mycal/web test`, `uv run --directory /Users/kaden/code/mycal/solver pytest`).
- Stage files by name. Never `git add -A`, `git add .` or `git add -u`.
- Never read `~/.pgpass` or any other credential file (`.env` values, key files, tokens), not even part of one. Never connect to Supabase or run any query against it, read-only included, unless my message asks for it then. For a hosted check, write the SQL and I run it in the Supabase SQL Editor.
- Migrations must not reach my real database (`mycal`) on their own. Only `uv run mycal-migrate` applies them; run it on `mycal` (or a hosted database) only when I say so. A migration that already ran on `mycal` is never edited: a fix goes in the next numbered migration, or I'm asked first and the changed file is re-applied by hand so the database never drifts from it.
- Hosted (Fly.io, Milestone 11e): the machines get only `mycal_app`'s and `mycal_job`'s database URLs (`mycal_job`'s through the session-mode pooler), never the owner's, since Fly secrets reach every machine. There is no release command: before a deploy that adds a migration, I run `uv run mycal-migrate --database-url <owner url>` from my Mac, then deploy. Locally `mycal_app` and `mycal_job` have no password (the local Postgres trusts local connections); on the hosted database both get one when we deploy, set from my Mac as the owner with psql's `\password <role>` (never `ALTER ROLE ... PASSWORD`, which puts the password in shell history and the server log) and kept only in Fly secrets.
- Every SQL statement is a round trip, and hosted ones cost far more than local ones: keep the statements per request from growing with the number of items (load related rows for a whole list in one query, never one query per item). `tests/test_api.py` checks the week, check-ins and projects requests. The Fly app runs in `iad`, next to the database in us-east-1.
- Hosted database URLs (Supabase, Connect in the dashboard; through the pooler the user is written `<role>.<project-ref>`): the API as `mycal_app` through the transaction pooler (port 6543), the job as `mycal_job` through the session pooler (port 5432, since it holds a session-level lock), and `mycal-migrate` as `postgres` (the owner) directly or through the session pooler, from my Mac only. Through the transaction pooler nothing may depend on the session: the API's connections prepare no statements and set nothing per session (the store sets UTC per transaction, and turns every timestamp into UTC as it's read), the user locks are transaction-level (`pg_advisory_xact_lock`), and nothing uses LISTEN/NOTIFY. After migrating, `mycal-migrate` fails if anyone but the owner, `mycal_app` and `mycal_job` (PUBLIC and Supabase's `anon`, `authenticated` and `service_role` included) can use a table, sequence or function, or if one of our roles is granted a command on a table under row-level security that no policy lets it use (it would silently see no rows). Supabase's `ensure_rls` event trigger turns row-level security on for every new table in `public`, so every new table needs a policy for each role granted on it, including tables only `mycal_job` uses; the check reads who should use a table from its grants.

## How to work with me

- I'm a CS student with a background in Java, C++ and Python. Explain non-obvious choices in a sentence or two, especially how something is modeled in CP-SAT.
- For anything bigger than a small fix, show a short plan first and wait for my OK.
- When we make a decision, record it in the same commit as the code. A rule every session must follow goes in CLAUDE.md. Anything about how the app works goes in docs/PRD.md, plus a row at the top of its decision log.
- Keep changes small: one logical change per commit, with a short imperative commit message.
- Before every commit, run `git status --short` on its own and show me the list. Ask me about any untracked file, and any file you didn't create or change in this session, before it goes into a commit. Then stage only that commit's files, by name. Never use `git add -A` or `git add .`.
- I use Windows and sometimes a Mac. When I need to run something myself, give commands for the machine this session is running on (it's in the session's environment info): PowerShell on Windows, zsh (the default shell in the macOS Terminal) on a Mac.
- Commit only when I ask. Never push, force-push or rewrite git history without asking.
- Read files under ~/.claude (plans, memory, tool results) with the Read tool, not cat or Python.
- The repo will be public. Keep my email out of project files (pyproject.toml, package.json and the like); my name is fine. Keep my real schedule out too: real week files go in `solver/weeks/` (gitignored), and examples and tests use made-up data.
- `docs/PRD.md` is the source of truth. If the code and the PRD disagree, or the PRD contradicts itself, ask me instead of guessing. Its decision log is newest first and wins over older sections.
