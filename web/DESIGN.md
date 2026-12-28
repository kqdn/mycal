# Design spec for web/

This is how the app looks. It comes from the Smart Scheduler Prototype canvas on claude.ai (the Week v4, Today and Add item screens). Colors, fonts and sizes live as variables in `src/tokens.css`. Components use those variables and never raw hex values.

`week-preview.png` next to this file shows the week grid built to this spec with a sample week.

## Principles

- **Light theme only** for now: a warm off-white page, white cards and one green accent. No dark theme until it's asked for.
- **Three kinds of blocks, told apart at a glance:** fixed events are dark slate, work the solver placed is light green, and finished work is grey and struck through.
- **Orange means "needs you":** deadlines, check-ins, changes and infeasible weeks. Nothing else uses it.
- **Everything clickable is at least 44px tall** (`--tap`). Blocks in the grid are the one exception (see Item details popover).
- **Times are 12-hour.** A single time is "2:00pm". A range is "2:00 to 3:30pm", dropping the first am/pm when both match ("11:00am to 12:30pm" keeps both). Hour labels are "8am", "12pm". Never put a dash between times.
- **Plain CSS** with no framework or component library, as decided in Milestone 2.

## Type

Use Inter for everything and Space Grotesk only for page titles. Load both in `index.html`:

```html
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Space+Grotesk:wght@500;600&display=swap" rel="stylesheet">
```

| Use | Font | Size / weight | Color |
| --- | --- | --- | --- |
| Page title ("Nov 16 to 22") | Space Grotesk | 28px / 600, letter-spacing -0.01em | `--text` |
| Dialog title ("New item") | Space Grotesk | 18px / 600 | `--text` |
| Eyebrow above a title ("Your week") | Inter | 13px / 500 | `--text-muted` |
| Section label ("Unscheduled") | Inter | 13px / 600 | `--text-muted` |
| Nav tab, primary button | Inter | 15px / 600 (inactive tab 500) | see Controls |
| Row title in a card | Inter | 15px / 600 | `--text` |
| Block title | Inter | 13px / 600, line-height 16px | depends on block kind |
| Block time, secondary text, hour labels, legend | Inter | 12px / 400, line-height 15px | `--text-muted` |
| Day header weekday / date | Inter | 12px / 600 and 16px / 600 | `--text-muted` / `--text` |

## Page layout

- **Top bar:** 64px tall, `--surface` background, 1px `--border` bottom border, 32px side padding. Tabs on the left are 64px tall with a 3px bottom border. The active tab has an `--accent` border and text. Inactive tabs have a transparent border and `--text-muted` text. The tabs are "Today", "Week", "Projects" and "Settings" (see Today view, Projects and Settings), with the "New item" primary button on the right on the Week page and "New project" on the Projects page.
- **Content:** max-width 1280px, centered, 24px top and bottom padding, 32px side padding, 16px gap between sections.
- **Title row:** the eyebrow and page title stacked on the left (2px gap). On the right, the previous and next week buttons (icon buttons, see Controls) with 4px between them. The two sides are aligned to their bottom edge.

## Week grid

- **Card:** `--surface`, 1px `--border`, radius `--radius-card`, overflow hidden. Inside, one scroller for both directions with an 840px minimum width, so narrow screens scroll instead of squashing the columns. The day header row is sticky at its top, inside that scroller, so the header and the columns always share one width, even when a scrollbar takes up room.
- **Columns:** a `--gutter` (56px) time column, then 7 equal day columns. Each day column has a 1px `--border` left edge.
- **Day header row:** 88px minimum height, 1px `--border` bottom edge. Each cell is centered, with 12px top padding and a 4px gap, and shows:
  - the weekday (12px / 600, `--text-muted`)
  - the date number in a 30px circle (16px / 600)
  - **Today:** the circle is filled `--accent` with white text, and the weekday turns `--accent`.
  - **Later:** a deadline pill goes under the date (`--attention-bg` background, `--attention-text` text, 12px / 600, radius `--radius-pill`, padding 2px 8px), for example "HW 10 due".
- **Hours:** each hour is `--hour-height` (52px) tall, with a 1px `--grid-line` line at each hour. Hour labels are right-aligned 8px from the gutter's edge and centered on their line.
- **Work frames:** time inside a work frame is `--surface` (white). Time outside every frame is `--bg`, the same warm off-white as the page, so the two read clearly apart. The prototype had no frames, so this is an adaptation: working hours read as the "paper," and the legend explains it.
- **Now line:** only on today's column. A 2px `--accent` line across the column, with a 10px `--accent` dot centered on its left end.
- **Initial scroll** (fixes weekend mornings being hidden): on load, scroll so the earliest block start across all 7 days, minus 30 minutes, is at the top. Weekend days count the same as weekdays. If the week has no blocks, use the earliest work frame start instead.

### Blocks

Blocks are positioned absolutely in their day column, inset 12px from the column's left edge and 4px from its right. Each block has radius `--radius-block`, 4px 8px padding, `overflow: hidden` and `box-sizing: border-box`.

| Kind | When | Background | Border | Title | Time |
| --- | --- | --- | --- | --- | --- |
| Fixed | API `fixed: true` | `--block-fixed-bg` | 1px `--block-fixed-bg` | `--block-fixed-text` | `--block-fixed-sub` |
| Placed | API `fixed: false` | `--block-flex-bg` | 1px `--block-flex-border` | `--text` | `--text-muted` |
| Done | block status done or partial | `--block-done-bg` | 1px `--block-done-border` | `--text-muted`, line-through | `--text-muted` |
| Missed | block status missed or unanswered | `--bg` | 1px dashed `--block-done-border` | `--text-muted` | `--text-muted` |
| Waiting for a check-in | checkable, ended, still planned | as its kind | 2px `--attention-border` | as its kind | as its kind |
| Locked (later) | placed by hand | same as Placed, plus a 14px lock icon at the top right | | | |

**Text by height** (fixes clipped titles on short blocks). The title never wraps: it stays on one line and ends with an ellipsis when it doesn't fit.

| Block height | Shows |
| --- | --- |
| 40px or more (1 hour and longer) | Title on line 1, time range on line 2, then " · 2 of 3" for one of an item's several sessions (Dec 12; not when squeezed beside an overlapping block, and the block's label says "session 2 of 3") |
| 20 to 39px (30 and 45 min) | One line: "Title · 2:00pm" (start time only), padding 2px 8px |
| Under 20px (15 min) | Title only at 11px with line-height 11px, no vertical padding (a 15 min block is 13px tall, 11px inside its borders) |

Each block also gets an accessible name with the full details, for example `aria-label="Call home, Thu 6:00 to 6:30pm"`.

### Click to add (between Milestones 7 and 8)

- **Click:** a click on an empty part of a day column (anything but a block, including work-frame shading and hour lines) opens the New item dialog on Exact time for that day, from the start of the slot under the click (the slot size setting) to an hour later, or to the start of the next block that day when that comes sooner, ending at 11:59pm at the latest. Everything else starts as in an empty New item dialog.
- **Hover:** over a slot that can take a click, the cursor is a pointer and a dashed outline shows the time it would add (the same length as the click): `left: 12px; right: 4px` like blocks, 1px dashed `--accent-tint-border`, radius `--radius-block`, no fill, with its start time ("3:15pm") in 12px `--text-muted` at the top left. Too short for that (a 15-minute outline), the time is 11px and centered with no top padding, as a 15-minute block shows its title. It never takes clicks itself. Only a mouse shows it: on a touch screen a tap would leave it stuck where the finger was, so touch and pen get no outline (a tap still adds).
- **Past slots:** a slot that has begun takes no click and shows no outline, since an item can't be added there.
- **Open popover:** a click that only closes an open block popover doesn't also open the dialog.
- Only a click counts, so Milestone 9's dragging can share the columns.

### Legend

Under the grid: a 1px `--border` top edge, 14px 16px padding, 12px `--text-muted` text, with 8px 22px gaps between items. Each item is a 14px swatch with radius 4px, styled like its block kind, followed by its label: "Fixed", "Placed by the solver", "Done", "Missed", then "Work hours" (an `--surface` swatch with a 1px `--border`, for the white time inside work frames). After "Placed by the solver", while the week has a block you placed by hand: the padlock (see Dragging a block) and "Placed by you".

## Other pieces

- **Unscheduled list:** a card (`--surface`, 1px `--border`, radius `--radius-card`) under the grid, headed "Unscheduled" as a section label. Each row is at least 56px tall with 14px side padding and a 1px `--divider` between rows. It shows the title (15px / 600) and the estimate under it (12px, `--text-muted`), for example "15m". An item with work that didn't fit adds the reason after the estimate, in `--attention-text` (it needs you), and the line wraps: "12h · 1h won't fit before Fri 5pm". Work that is only waiting for its deadline to come within planning range is normal and gets no reason, so it isn't listed here. While a proposal waits, the list is the one of the plan the grid shows.
- **Attention banner** (a week that can't be loaded, a failed change): `--attention-bg` background, 1px `--attention-border`, radius 12px, 12px 16px padding. The title is 14px / 600 in `--text`. The body is 13px in `--attention-text`. Example: "This week couldn't be loaded" / the server's sentence. A banner about something you did, like a delete that failed after its popover closed, has a close button on the right: a 44px square, no background, "×" at 20px in `--attention-text`. Banners about the week itself have none.

## Add item dialog (Milestone 3)

This is the prototype's Add item screen, adapted from a phone sheet to a desktop dialog. `add-item-preview.png` shows it with "Any of these days" selected.

It adds one token to `tokens.css`: `--scrim`, the backdrop behind dialogs (`--text` at 40%).

### Container

- **Editing:** the same dialog edits an item (see Item details popover, Editing).
- **Element:** a native `<dialog>` opened with `showModal()`. That keeps focus inside the dialog and makes Esc cancel, with no extra code.
- **Backdrop:** `--scrim`.
- **Box:** 480px wide (full width minus 32px on narrow screens), at most the window height minus 64px (minus 32px on narrow screens, where the header and body side padding drop to 16px). `--bg` background (the off-white, as in the prototype), radius `--radius-card`, no border, no shadow.
- **Header:** stays put while the body scrolls. Padding is 20px 24px 12px. It has three parts in a row:
  - "Cancel" on the left: a text button, 15px / 500, `--text-muted`, 44px tall, no background.
  - "New item" in the middle, centered: Space Grotesk 18px / 600.
  - "Add" on the right: a primary button.
- **Body:** 0 24px 24px padding, a 16px gap between field groups, and it scrolls when the dialog is taller than the window.
- **Page behind:** doesn't scroll while the dialog is open. Wheel and touch scrolling stay inside the body and never reach the week grid.
- **On open:** focus goes to the Title field.

### Fields, in this order

Flexibility comes before Estimate, unlike the prototype. Choosing "Exact time" hides the estimate fields, and hiding things below the control you just clicked doesn't make the page jump under your cursor.

1. **Title:** a text input. Required.

2. **Flexibility:** a label, then a radio group inside a card (`--surface`, 1px `--border`, radius `--radius-input`, overflow hidden).
   - **Rows:** one 44px row per preset, 15px text, 14px side padding, and a 1px `--divider` between rows. The presets are Exact time, Any time on a day, Time range on a day, Any of these days, Every one of these days, and Before a deadline. Custom stays out until painted windows exist.
   - **The selected row:** `--accent-tint` background, 600 weight, and an 18px `--accent` check on the right.
   - **Its fields panel:** directly under the selected row, with an `--surface-sunken` background, 12px 14px padding, a 10px gap, and a 1px `--divider` below. Only the selected preset's panel is shown.

   | Preset | Panel fields |
   | --- | --- |
   | Exact time | Date, then start time "to" end time |
   | Any time on a day | Date |
   | Time range on a day | Date, then start "to" end |
   | Any of these days | Weekday picker, then an optional "Only between" start "to" end |
   | Every one of these days | The same as Any of these days |
   | Before a deadline | Due date and due time |

   - **Time pairs:** on one row, as `[start] to [end]`. The inputs are 44px tall, radius `--radius-control`, with centered text. "to" is 14px in `--text-muted`.
   - **Overnight times:** an end time earlier than the start time means the next day. The summary line says so.
   - **Outside your work hours:** when any part of a Time range on a day, Any of these days or Every one of these days range falls outside the work frames on the days it applies to, a 12px `--text-muted` line "Outside your work hours" shows under the start/end pair. It is informational only and never blocks Add, since a range overrides the work frames.
   - **Weekday picker:** seven segmented buttons (Mon to Sun) with a 6px gap, sharing one row. Each is 44px tall, 13px / 600. At least one day is required.
   - **Optional fields:** labels inside a panel use the normal label style (13px / 600), and optional ones end with "(optional)" in `--text-muted` 400, as in "Only between (optional)".
   - **Dates and times:** dates use native `<input type="date">`, styled like the text inputs; times use the clock picker (see Time pickers). No date library.
   - **Summary line:** every panel ends with one line saying what the solver will get, in 12px `--text-muted`. It updates as you type. This comes straight from the prototype. Examples:
     - "The solver sees: Mon, Wed, Fri this week (Nov 16 to 22), 4:00 to 9:00pm". An "Any of these days" item belongs to the week being viewed, so its summary always names that week. (`add-item-preview.png` predates this and shows the line without the week.)
     - "The solver sees: 30m on each of Wed, Thu, Fri this week (Nov 16 to 22), 6:00 to 8:00pm". An "Every one of these days" item lists only the picked days that still have room for a whole session (picked days that have passed, and today if too little of it is left, drop out). It leaves out the length until Each day is valid, and says nothing when no picked day is left.
     - "Due Wed, Nov 18 at 11:59pm"
     - "Thu, Nov 19, 11:00pm to 1:00am (ends the next day)"

3. **Estimate and Longest session:** two inputs side by side with a 12px gap. Both are hidden when Exact time is selected, since the start and end set the length, and when Every one of these days is selected, which uses Each day instead.
   - **Estimate** (required): a length picker (see Time pickers), from 0 h 0 min.
   - **Longest session** (optional): a length picker too; 0 h 0 min is no limit. Under the pair, a 12px `--text-muted` hint: "Longer work is split into sessions up to this length. 0 h 0 min is no limit." On a phone the two stack, one per row.

   - **Each day** (Every one of these days only, required): in place of the pair, one length picker, up to 24 h. Under it, a 12px `--text-muted` hint: "One session this long on every day you picked that hasn't passed."

   - **Planned as:** when a length is off the slot grid, a 12px `--text-muted` line under its field gives the length the planner uses, such as "Planned as 30m". Estimate and Each day round up, and Longest session rounds down, never below one slot. The summary line uses the planned length too. It's informational only and never blocks Add.

4. **One session per day:** a switch row inside a card, styled like the prototype's "Check in when it ends" row.
   - **Text:** the title "One session per day" (15px / 600), with "Puts each session on a different day." under it (12px, `--text-muted`).
   - **When it shows:** only when Longest session is set and shorter than Estimate, because otherwise there's only one session.

5. **Don't shorten sessions (Milestone 8):** a switch row like One session per day, under it.
   - **Text:** the title "Don't shorten sessions" (15px / 600), with "If a session doesn't fit, it's left out whole instead of cut short." under it (12px, `--text-muted`).
   - **When it shows:** for every item with work to place, so not for Exact time. Off by default. Gym is the example: a cut-short session is no use.

6. **Check in when it ends (Milestone 7):** a switch row like One session per day, always shown.
   - **Text:** the title "Check in when it ends" (15px / 600), with "Asks Yes, Partly or No after each session." under it (12px, `--text-muted`).
   - **Default:** on, except for Exact time, where it starts off (meetings and appointments). A lecture can be switched on. Once switched by hand, changing the preset doesn't change it.
   - **If missed:** shown under the switch while it is on, 8px below it. A label "If missed", then a segmented choice like Repeats: "Reschedule", "Catch up", "Skip", "Ask me". Default: Reschedule. Exact time has no Reschedule, since it can't move, and Skip is selected in its place. A 12px `--text-muted` line under the choice says what it does:
     - Reschedule: "The missed time goes back into the plan."
     - Catch up: "Adds a catch-up item, due by its deadline or before the next one."
     - Skip: "Nothing moves. It's only logged."
     - Ask me: "You choose each time."

### States

- **Add button:** enabled except while saving. Pressing it with errors sends nothing: every error shows at its field, and the first one in the form scrolls into view and gets focus. While saving, it reads "Adding..." and the whole form is disabled. Saving re-plans the weeks the item touches. That usually takes a second or two, and can take longer on busy weeks, up to the planner's work limit.
- **Field errors:** shown under the field in 12px `--attention-strong`, with the field's border in `--attention-strong`, never only in the banner. The field is marked invalid and points at its message, for screen readers. Messages say how to fix the problem:
  - "Pick a length longer than 0 min." (Estimate or Each day left at 0 h 0 min)
  - "Pick at least one day."
  - "That deadline has already passed."
  - "None of these days has room left this week." (Every one of these days, under the weekday picker)
- **Server errors** (a 422 or anything else): errors that aren't about one field, like "doesn't fit", show in an attention banner at the top of the body with the server's message, and the body scrolls to the top so the banner is in view. Everything you typed stays in the form.
- **Success:** the dialog closes and the grid shows the re-planned week.

## Item details popover (Milestone 3)

The popover is where an item's details and actions live. Milestone 3 has one action, Delete. Milestone 4 adds Edit next to it, so the layout already has room for a second action.

### Opening and closing

- **From a block:** clicking a block, or pressing Enter or Space on it, opens the popover for that block. Blocks are buttons, so the keyboard reaches each one.
- **From an Unscheduled row:** a "More" icon button at the right end of the row opens the same popover, anchored to the row. The icon is three horizontal dots, 18px, stroke `--text-muted`, inside a 44px square transparent button.
- **Closing:** Escape, clicking anywhere outside it, or opening another block's popover closes it. Use the native `popover="auto"` attribute, which does all three with no extra code. Focus then returns to the block or button that opened it.
- **Only one at a time.**

### Box

- **Position:** next to what opened it, 8px away. To the right of a block when there is room, otherwise to its left. Its top lines up with the block's top, moved up or down as needed so it stays inside the window with 16px to spare. Under an Unscheduled row's button, right-aligned with it.
- **Look:** 300px wide (full width minus 32px on narrow screens), `--surface` background, 1px `--border`, radius `--radius-card`, 16px padding, a 12px gap between parts. No shadow; the border and the white card on the off-white page are enough.

### Content, top to bottom

1. **Title:** the item's title, 15px / 600, `--text`. It wraps instead of being cut off.
2. **When:** the block's day and time range, 13px, `--text`, for example "Tue, Nov 17, 2:00 to 2:30pm". A block that crosses midnight gives its full range: "Fri, Nov 20, 5:00pm to 2:00am (ends the next day)".
3. **Kind and sessions:** one line in 12px `--text-muted`.
   - "Fixed", "Placed by the solver", or "Placed by you" for a session you moved (Milestone 9).
   - If the item has more than one session, add where this one fits and how much of the work is placed, for example "Placed by the solver · Session 2 of 4 · 2h in all". When the placed minutes are less than the estimate (work that didn't fit, or not yet within planning range), say so instead: "Session 2 of 2 · 2h of 4h placed". "In all" is only for an item whose work is all placed. Sessions are counted across every week, in time order, and only blocks that hold the work count: planned, done, partly done or waiting for a check-in. A missed block has no number (Dec 12), since its work went back to planning or was dropped. The week response carries what this needs for each block: its session number, the item's session count, its placed minutes and its estimate.
   - If the block has already started: "Already started", because the solver no longer moves it.
   - For an Unscheduled row instead of a block: its reason, the same text as the row ("1h won't fit before Fri 5pm"), or "Not scheduled: it has no times to go in yet" if it has none. Then its estimate, for example "· 15m".
   - **Due line:** a "before a deadline" item adds a line under the kind line, same style: "Due Fri, Nov 27, 5:59pm". Two weeks' homework from one series can share a week (work goes in the earliest week with room), and this tells them apart.
4. **Actions:** a row of buttons at the bottom, centered, with an 8px gap. Every button row in the popover is centered: the actions, the delete confirm, and a series' Edit which? / Delete which? choice.
   - "Edit", a secondary button, left of "Delete item", also secondary. The two share the row in equal halves (a two-column grid with the 8px gap), so the row looks the same on every popover. Edit opens the item in the edit dialog (see Editing). While the item loads it reads "Opening..." and both buttons are disabled. If loading fails, a 12px `--attention-strong` line under the actions says "Couldn't open it:" and the server's message.
   - For a Custom item, Edit is disabled, and a 12px `--text-muted` line under the actions says "Change Custom items in their week file."
   - For a checkable block that has started, "Check in" (or "Change answer" once answered) goes above them, full width on its own row, 8px above Edit and Delete item. It closes the popover and opens the check-in dialog (see Check-ins).
   - For a work session or fixed event that hasn't ended (before it starts or while it runs), or a checkable one that ended and is waiting for its check-in, "+15 min" goes above them the same way, after Check in (Milestone 9). Its label is one slot of the slot setting: "+15 min", "+30 min", "+1h". It closes the popover; a session grows by one slot and locks, and the item's estimate grows with it; a fixed event's end moves one slot later (that date only, for a repeating one). When nothing else moves it saves right away, so tapping it again (after reopening the popover) adds another slot; when later sessions have to move, the new plan shows instead. To take the time back, lower the estimate (Edit, or Edit project for a subtask): a locked session that then covers more than the estimate is cut back from its end in the new plan (Dec 10), so one that ran into a fixed event ends where it did before.
   - For a session you placed by hand that hasn't started, "Unlock" goes above them the same way (Milestone 9). It closes the popover and shows a new plan that hands the session back to the planner.
   - A kept session of a deleted item (see Deleting) shows its lines and "Deleted. This session stays as a record." in hint text, with no buttons. E and Delete do nothing on it.
5. **Check-in line (Milestone 7):** under the kind line, 13px `--text`, when there is something to say: "Waiting for a check-in", "Done", "Partly done: 30m of 1h · The rest is rescheduled", "Missed · Caught up later", "No answer · Skipped", or "Missed · Waiting for your choice" while an Ask waits.

### Deleting

- **What it deletes:** the whole item, with every session in every week, past sessions included. The button says "Delete item" for that reason. Deleting a single session isn't offered: the solver would just place that work again.
- **Imported items:** deleting an item that came from a week file doesn't stop a later `mycal-import --replace` of that file from bringing it back.
- **Confirming:** pressing "Delete item" swaps the actions row, in place, for a confirm row. Nothing else opens.
  - The question, 13px / 600 `--text`: "Delete this item?", then a 12px `--text-muted` line saying what goes: "All 4 sessions go, in every week." or "Its one session goes." or "It has no sessions yet."
  - Two buttons, centered: "Cancel" (secondary) and "Delete" (secondary, with `--attention-strong` text and border). Focus moves to "Cancel".
  - Cancel brings the actions row back. Escape still closes the whole popover.
- **While deleting:** the solver re-plans the weeks the item was in. That usually takes a second or two, and can take longer on busy weeks, up to the planner's work limit. "Delete" reads "Deleting..." and both buttons are disabled. The grid stays as it was until the delete finishes, so nothing jumps around. Closing isn't blocked: Escape and clicking outside close the popover as usual (plain `popover="auto"`), the delete keeps running, and the grid updates when it finishes.
- **When it's done:** the popover closes and the grid shows the re-planned week. Focus goes to the grid's scroll area, since the block it came from is gone.
- **If the planner runs out of time:** the item is still deleted, and the weeks it was in re-plan when next viewed. The popover closes as when it's done.
- **If it fails:** if the popover is still open, the confirm row stays, and a line under it in 12px `--attention-strong` says what went wrong, using the server's message, for example "Couldn't delete it: Can't reach the planner." The buttons are enabled again so it can be retried. If the popover was already closed, the page's attention banner shows the same message instead.
- **If the item was already gone** (a 404, say it was deleted from another tab): the popover closes and the week reloads, without an error.
- **One session (Dec 11):** on a session with no answer yet (not started, running, or ended and waiting for its check-in; one without check-ins only until it ends) of flexible work with other sessions (not a fixed event), the confirm asks "Delete which?" with "This session deletes only this one and takes its time off the item. Whole item: " and the usual line, and the buttons "Cancel", "This session" and "Whole item". For a series occurrence the buttons are "Cancel", "This session", "This week" ("This date" when the series isn't N times a week) and "All", and the line starts with the same sentence, then "This week skips the week of Mon, Nov 16" in place of "This skips only…". The row wraps when they don't fit. This session removes that block and lowers the item's estimate by its length, so a 3 times a week item gets 2 sessions that week (an "every one of these days" item loses that day instead: Mon, Wed, Fri becomes Mon, Fri); it saves at once when no other session moves, else shows a new plan to accept, like "+15 min".
- **Items with check-in history (Milestone 7):** they are archived, not deleted, but the page still says Delete everywhere: "Delete item", "Delete this item?", "Delete" ("Deleting..."). The confirm's detail says what stays instead of "All 4 sessions go": "The 2 sessions ahead go. The 3 sessions that already started stay on your calendar." (or "The one session ahead goes.", "The session that already started stays on your calendar.", and only the second sentence when nothing is ahead). The sessions that started stay in the grid as they were, as a record. For a series, This adds ", keeping its sessions that started on your calendar" to its line.

### Editing (Milestone 4)

- **Opening:** Edit closes the popover and opens the Add item dialog in edit mode, filled in with the item as stored. Lengths show as stored, so a 20m estimate saved before the pickers shows "20 min" (kept as an extra choice) with "Planned as 30m" under it. If the item is already gone (a 404), the popover closes and the week reloads, as for a delete.
- **Header:** "Edit item", and the primary button reads "Save" ("Saving..." while saving). Everything else matches adding: the same fields, errors at their field, and server errors in the banner (titled "Couldn't save it").
- **Imported items:** an item from a week file shows a 12px `--text-muted` line at the top of the body: "From 2026-11-16.toml. Importing that file again with --replace undoes this edit."
- **Past items:** a title or length can always be changed. When the item is (its day, times, days or deadline) only has to lie ahead if it changes, so a past item doesn't show "already passed" errors until its time is changed.
- **What carries over:** sessions that already started or are done stay and count toward the work, and the rest is re-planned. A change that doesn't fit is refused with the reason, and nothing changes.
- **Done:** the dialog closes, the grid shows the re-planned week, and focus goes to the grid's scroll area, since the block may have moved.

### Past blocks

Blocks that already started can be opened like any other, with the "Already started" line as the reminder. A checkable one can be checked in from its popover. Deleting an item with check-in history keeps its sessions that started (see Deleting); one without is deleted as before.

### Exception to the 44px rule

Blocks are clickable, but a block's height comes from its length (a 15 min block is 13px tall), so it can't always be 44px. This is the one exception to "everything clickable is at least 44px". Every block is still reachable with the keyboard, and the Unscheduled "More" button is a full 44px.

## Check-ins (Milestone 7)

When a checkable session ends, the page asks how it went. Notifications (Milestone 11e, see Notifications) will point to the same check-in; until the server sends them, the asking happens on the Week page.

- **Banner:** above the grid, in the attention style (orange: check-ins need you), on any week while something waits. Title: "1 session to check in" or "3 sessions to check in". Then one row per session, earliest first, at least 56px tall with a 1px `--attention-ring` line between rows: the title (15px / 600) and its day and time under it (12px `--text-muted`), with " · Waiting for your choice" for an Ask that went unanswered, and a "Check in" secondary button on the right, vertically centered. The button never shrinks or wraps (`.check-in-button`), so it is the same size in every row; the title and time take the rest of the row and wrap instead. Clicking anywhere on the row does the same as its button (Dec 10); the row dims to 70% while pressed. Keyboards and screen readers use the button.
- **Refreshing:** the page asks the server for the list when it loads, after every change, and every minute. A session left unanswered for 4 hours counts as No, and that can re-plan, so when the server's list changes on its own, the week reloads.
- **Dialog:** a native `<dialog>` like the Add item dialog (same box, header and body), titled "Check in", or "Change answer" for a block already answered. The primary button reads "Save" ("Saving..."). In the body, in order:
  1. The session: its title (15px / 600) and "Tue, Nov 17, 9:00 to 10:00am · 1h" (12px `--text-muted`).
  2. **Did you do it?** ("Did you go?" for a fixed event) A segmented choice: "Yes", "Partly", "No". Nothing is picked at first, except the earlier answer when changing one. The picked answer's line goes under it (12px `--text-muted`): "Marks it done.", "Log how much you got done. The rest counts as missed.", "Marks it missed."
  3. **How much did you get done?** (Partly only): a length picker like Estimate, up to 24 h. It must be longer than 0 min and shorter than the session.
  4. **The time you missed** (No), or **The rest** (Partly): a segmented choice of "Reschedule", "Catch up", "Skip" (no Reschedule for a fixed block), starting on the earlier answer's choice when changing one, else on the item's If missed choice, or on nothing for Ask me. The line under it says what the choice does, as in the Add item dialog, until the tile below can show it.
  5. **The tile:** once the answer and choice are complete, the server works out what they would do (nothing is saved) and a tile shows it: full width, 12px 14px padding, an 8px gap, a 1px dashed `--text-muted` border, radius `--radius-input`, `--bg` fill. A 12px / 600 `--text-muted` label, the title (16px / 600), then 13px rows with a 64px `--text-muted` key:
     - Catch up: "Creates a catch-up item", its title, **Estimate** "1h 15m (1h missed × 1.25 for a recording)" (with ", rounded up to 15m" when it was), **Due** "Before Wed, Nov 25, 7:30pm (next session)" (or "Project 3 is due", "a week from now"), **Placed in** "Your usual work frames". The tile is a button, with "Edit" in `--accent` at the right of the label: it opens the New item dialog over this one, titled "Catch-up item", filled in from the tile, without Repeats, and its primary button reads "Save and plan" ("Saving..."). That saves the answer and the changed item together. Its Cancel goes back to the check-in with nothing saved.
     - Reschedule: "Reschedules the missed time", the item's title, and "45m goes back into Essay draft and is placed again."
     - Skip: "Skips the missed time", the item's title, and "The 45m is only logged. Nothing is placed again."
     - A refusal from the server shows as a field error under it.
  6. **Finished the whole subtask** (Part B; a subtask's session not answered yet): a full-width secondary button, "Finished the whole subtask", above the footer (on the phone, under the confirm button). It saves at once, without Save: Yes for this session, the subtask done and its sessions ahead removed, with the check-off bar's Undo. This is how iOS gets the choice, since its notifications show no buttons. A refusal shows in the "Couldn't save it" banner.
  7. **Footer** (a session not answered yet): "No answer by 10:15pm counts as missed. You can change it later." (12px `--text-muted`, centered), with the day in front when it isn't today.
- **Errors:** at their field, like the Add item dialog: "Pick Yes, Partly or No.", "Pick a length longer than 0 min and shorter than the session's 1h.", "Pick what happens to the time you missed." A refusal from the server (the missed time can't go anywhere) shows in the banner at the top of the body, "Couldn't save it", and the form stays, so another choice can be picked.
- **Fewer sessions:** when the answer would leave an "N times a week" item with fewer sessions, the server asks first. The dialog shows a banner, "Fewer sessions", with the server's sentence ("Workout gets 2 of 3 sessions this week: only Wed and Fri are left.") and "Save anyway to accept it.", and the primary button reads "Save anyway". Changing the answer takes the question away.
- **Done:** the dialog closes, the grid shows the re-planned week, and the banner drops the session.

## Compare view (Milestone 8)

A change doesn't save right away. The server works it out and holds it as a proposal, and the Week page shows it until it is accepted or discarded. One proposal waits at a time.

- **What proposes:** adding, editing and deleting items and repeating items, making an item repeat, and frame and rule changes. A check-in proposes only when it moves work (Reschedule or Catch up, and always when the catch-up item was changed). Yes and Skip save right away, since nothing else in the plan changes. A frame or rule change made on Settings switches to the Week tab, which shows the proposal.
Laid out after prototype v4 (Week and arrangements, compare toggle), with one proposal instead of its option stepper.

- **Title row:** the eyebrow reads "Previewing: Add Essay" (the change's summary) on the new plan and "Your current plan" on the current one. On the right, before the week arrows and wrapping under the title on a narrow screen, with 10px gaps:
  - **Plan toggle:** one button, 44px tall, 0 16px padding, radius `--radius-control`, 14px / 600, with a 16px swap icon (two opposite arrows) before its label. The label names the plan on screen: "New plan" in `--accent` with `--accent-contrast` text (filled), or "Current plan" in `--surface` with a 1px `--border` and `--text` (outlined). Its width fits the longer label, so it doesn't jump. A click flips the grid and the Unscheduled list to the other plan; its tooltip and accessible name say what a click does ("Switch to current plan", "Switch to new plan"), and the tooltip adds its shortcut, "(S)". S does the same as a click. It starts on New plan for each new proposal. On screen the proposal is "the new plan": both buttons name a plan.
  - **Back to edit** or **Discard** (secondary), and **Accept** (primary). Back to edit shows when a dialog made the new plan (see Back to edit below); otherwise it's Discard. They read "Opening...", "Discarding..." and "Accepting..." while running, and both are disabled then. Accept is disabled while the current plan shows (`--block-done-bg` with `--text-muted`, as in the prototype), so you accept what you're looking at.
- **Changes card:** above the grid, under the check-ins banner: `--attention-bg`, 1px `--attention-border`, radius 12px, 12px 16px padding, 10px gaps. In order:
  1. "3 changes from your current plan" (14px / 600), or, with no change in the week, "No blocks move in this week" when another week changes and "No blocks move" when none does (the change may only reach the item itself, like a switch), with the hint "Accept still saves the change itself (Change Problem set 9)." Otherwise a 13px hint: "Orange outlines are the new spots in the new plan. Click a change to jump to it and see where it was." or, on the current plan, "Orange outlines are blocks the new plan changes. Click a change to jump to it and see where it goes."
  2. **Change tiles:** one per block that differs, in the order they come in the week, in a grid of tiles at least 220px wide with 8px gaps. Each is a button at least 44px tall, 6px 12px padding, radius `--radius-control`, `--surface`, 1px `--attention-border` (on hover `--attention-bg` with an `--attention-strong` border; 2px `--attention-strong` when selected). At its right, "Show" in 13px / 600 `--accent` (like the catch-up tile's "Edit"), "Showing" while selected, so it reads as a button. On the left, the title (13px / 600) over a 12px `--text-muted` line, "Moves from Mon 5:00pm to 6:00pm" (the day again only when it changes: "Moves from Thu 4:30pm to Fri 4:00pm"), with " · 2h becomes 1h 30m" when the length changes too, "2h becomes 1h 30m", "New · Wed, Nov 18, 2:00 to 4:00pm" or "Off this week · was Thu, Nov 19, 6:00 to 8:00pm" (deleted, or moved to another week). Clicking a tile selects its change and scrolls the grid to its block (centered, up and down, and sideways on a narrow screen), or to its other spot when the shown plan has no block for it; clicking it again lets go. Clicking a changed block in the grid selects it without scrolling, since it is already in view.
  3. **Other weeks:** a line per other week the change re-planned whose blocks change, "Also 2 changes in Nov 23 to 29" (13px / 600 `--attention-text`), then a "Show" button (13px / 600 `--accent`, at least 44px tall) that opens that week, still in the compare view. Up to two other weeks get a line each, in week order; three or more get one line for all of them, "Also changes in 6 more weeks, Nov 23 to Jan 3", whose Show opens the first, so a series change doesn't fill the card with a line per week.
  4. **Didn't fit:** a 12px / 600 label, then a row per item with work the proposal leaves over that wasn't left over before, across every week it re-planned: the title, and the reason in `--attention-text` ("1h won't fit before Fri 5pm").
  5. Fixed events that overlap: "Lecture and Dentist overlap" in 13px / 600 `--attention-text`. Only blocks still planned count: one already checked in (done, partly done, missed, unanswered, rescheduled or skipped), or kept as a record of a deleted item, is history, not a clash.
  5. A failed Accept or Discard shows as a field error at the bottom.
- **Changed blocks:** in the plan that shows, a block the proposal changes gets a 2px `--attention-strong` border (3px 7px padding, 1px 7px when short) and, in place of its time, a tag in 12px / 600 `--attention-text` with a 12px arrow: "From 6:00pm" on the proposal, "To 4:30pm" on the current plan, with the day only when it changes ("From Thu 4:30pm"). The arrow points up or down for a move within a day, left or right to another day. A new block's tag is "New" (on the proposal only), a block leaving the week is "Off this week" (on the current plan only), and a block that only changes length is "Was 2h" and "Becomes 1h 30m", with no arrow. Clicking a changed block selects its change instead of opening its popover.
- **Selected change:** its block gets a 3px `--attention-ring` ring (an outline, since there are no shadows), its tile the thicker border, and its other spot shows as one dashed outline: 2px dashed `--attention-strong`, radius `--radius-block`, placed like a block, with a label at its top right ("Was here" on the proposal, "Moves here" on the current plan, or for a block that only changes length its other length: "Was 7h", "Becomes 6h"; 12px / 600 `--attention-text` on `--attention-bg`, radius 4px, 0 5px padding). A change with no other spot in the shown plan (a new block, seen on the proposal) shows none.
- **Legend:** while a proposal waits it adds "Changes in the new plan" (a flexible swatch with the 2px orange border) and "Other spot for the selected change" (a 2px dashed orange swatch).
- **Not taken from the prototype:** the option stepper ("Option 2 of 4": one proposal at a time), the fixed 8am to 9pm grid (the grid stays 24 hours and scrolls), the lock icon (locked blocks come with Milestone 9), and the shadow ring.
- **Scroll:** when a proposal comes, the grid scrolls to the earliest block it changes in the week, minus 30 minutes, on any day (not the week's earliest block, which may be unrelated night work). Flipping between the plans keeps the scroll, so the change stays in view in both. Saving or accepting keeps it too; only another week, or a new proposal, scrolls again.
- **While it waits:** New item, a click on an empty slot, E and Delete, the popover's Edit, Delete item and Check in, and the check-ins banner's Check in buttons are disabled. The popover says "Accept or Discard the proposed change first." The server refuses other changes too.
- **Back to edit:** when the new plan came from a dialog (New or Edit item, a repeating item, a check-in and its catch-up item, a project, a frame or a rule), the plan is dropped and that dialog reopens as it was when saved, on its own page (Projects, or Settings). Save plans it again; Cancel or Esc in the dialog throws the change away, since the plan is already gone. A new plan from a drag, the popover's Delete, a dialog's Delete button or the Today page, or one still waiting after a page reload (the form is kept only in memory), gets Discard instead.
- **Accept or Discard:** the card and controls go and the grid shows the plan that was kept, saved or not. If nothing waits any more, the week just reloads.
- **The new plan changed while shown (Milestone 11e):** a check-in that goes unanswered (the every-minute job, or another view) is carried into the waiting plan, which moves to a new version. Accept on the version on screen saves nothing: the week reloads with the updated plan, still waiting, Back to edit kept, under the page banner "The new plan was updated" / "A check-in went unanswered while you were looking, so the new plan was updated. Look it over, then accept again." So Accept only ever saves the plan you looked at.
- **Dropped:** a check-in left unanswered saves on its own, and that drops the waiting proposal. The next week shows a dismissable banner, "Proposed change dropped", with the server's sentence.

## Overlapping blocks (Milestone 9)

Blocks that overlap in a day (double-booked fixed events, or a session given more time that ran into one) sit side by side instead of on top of each other, as in most calendars. Blocks that overlap directly or through a chain form a group that splits the column's block area (12px in from the left, 4px from the right) into equal lanes with 2px between them; each takes the leftmost lane free at its start, so the earlier one is on the left. A block that overlaps nothing keeps the full width, and blocks that only touch end to start don't count. In the compare view, a changed block squeezed into a lane shows only its tag's arrow (or its word, like "New", when it has none), since "From 9:00pm" doesn't fit; the full text shows on hover and stays in the changes card. On a fixed event's dark fill, a change tag and its arrow use `--attention-ring`, the light orange, instead of `--attention-text`, which is too dark to read there. There is no banner for overlaps in the saved plan: seeing them side by side is enough. A waiting new plan still names its overlaps in the changes card ("Lecture and Dentist overlap"), since that's when you decide.

## Dragging a block (Milestone 9)

- **What drags:** a work session or a fixed event that isn't answered yet: before it starts, while it runs, or, with check-ins, after it ends until its check-in (not an answered session, one without check-ins that has ended, a kept record of a deleted item, or a Custom fixed event the edit dialog can't change), and not a piece that began the day before. Its cursor is `grab`.
- **While a new plan waits:** nothing can move, but a drag still follows the pointer so it doesn't look broken: the ghost is refused (orange) at every spot, its label says "Answer the new plan first (A or Esc)", and dropping snaps back. Escape during any drag only cancels the drag; it doesn't reach the Esc shortcut that discards a new plan.
- **Starting:** a mouse or pen press becomes a drag once it moves 4px, so a click still opens the popover. A finger long-presses 400ms first, so a swipe still scrolls; once the drag starts the page stops scrolling under it.
- **While dragging:** the block stays in its spot at 40% opacity, and a ghost shows where it would land, snapped to the slot grid (nearest slot), in any day of the shown week, keeping its length: `left: 12px; right: 4px`, 2px dashed `--accent`, `--accent-tint` fill, radius `--radius-block`, its time range in 12px / 600 `--text` on one line. A reason or warning (below) is a label hanging 4px under the outline, exactly as wide as it: 2px 8px padding, 1px `--attention-strong` border, radius `--radius-block`, `--attention-bg`, 12px / 600 `--attention-text`, wrapping instead of being cut off, so it reads the same whatever the session's length. Near the top or bottom of the grid, the grid scrolls.
- **Refused spot:** a spot that would end by now (a start in the past is fine if it ends later, so a running session can move to when it began), or one over a fixed event, a finished session, a session placed by hand or one that started, the ghost turns `--attention-strong` dashed on `--attention-bg` and says why in its label: "Already past", "Linear algebra is there". Dropping there snaps back. Sessions the planner placed don't refuse it; they move in the new plan.
- **After it's due:** a spot that ends after the item's deadline is allowed (say, after an extension), but warned about: the ghost keeps its accent outline and its label says "After it's due". In the new plan, that change's tile adds the same words ("Moves from Fri 12:00am to Sat 1:30am · After it's due"), for any block that ends after its deadline there.
- **Dropping:** on a free spot it reads "Moving..." until the new plan comes back, then the compare view shows it ("Move Essay"). Dropping where it already is, or pressing Escape, does nothing. A move the server refuses shows its sentence in a page banner, "Couldn't move Essay".
- **Fixed events:** a fixed event may land on anything (double booking, marked in the new plan; sessions move around it), so only the past refuses it. Dropping it changes the event's time through the same edit as the dialog, as a new plan ("Change Lecture"). A one-off event goes straight there. A repeating one that has started also goes straight there, moving only its own date. For a repeating one that hasn't started, a popover like the item details popover opens beside the drop with the title, "Move which?", "This event only moves this date. This and following moves this date and every later one." and its buttons stacked full width, one per row: This event only, This and following, then Cancel. Focus starts on Cancel, so Enter moves nothing. This event only edits that date, which then keeps its own time when the series changes later. This and following splits the series there (POST /api/series/{id}/split): dates before it keep their time, and from the earlier of its date and the drop on, the series gets the new time, and for a weekly series moved to another day, that weekday in place of the old one. A later date edited on its own keeps its time. Escape or a click outside cancels, and the event stays put. Fixed events don't lock: they are always kept where they are anyway.
- **Placed by you:** a moved session is locked. It shows a padlock before its title (10px, stroked in the title's color, 4px gap), its popover says "Placed by you" and offers Unlock (see Item details popover), and the legend adds "Placed by you".

## Repeat (Milestone 6)

Draft by Claude, for me to review. A repeating item is a series: the item's fields plus how it repeats. Each date it repeats on gets its own occurrence, which is a normal item on the grid.

### Repeats field (New item dialog)

- **Where:** right after Flexibility, before Estimate. It changes which date fields Flexibility shows, so it sits next to them.
- **Choice:** a label "Repeats", then a segmented choice filling the row: "Never", "Weekly", "Daily". Default: Never, so a one-off item is added exactly as before. For "Any of these days" and "Every one of these days" the choice is "Never" and "Every week", since those repeat as a whole week. Switching to one of those presets while Daily is picked switches to Every week.
- **Its fields:** when it isn't Never, a card under the choice (`--surface-sunken`, 1px `--border`, radius `--radius-input`, 12px 14px padding, a 10px gap, 8px below the choice) holds, in order:
  - **On** (Weekly only, not for days presets): the weekday picker. Choosing Weekly picks the start date's weekday to begin with. At least one day is required.
  - **Every N weeks / days:** "Every", a 72px wide numeric input (default 1), then "weeks" or "days", on one row.
  - **Starts and Ends (optional):** two date inputs side by side, like Estimate and Longest session. Starts defaults to the form's date (today if it is in the viewed week, else its Monday). A days item repeats from the Monday of the week Starts falls in, and a hint under the dates says so: "Repeats as a whole week, starting on the Monday of its start date."
  - **Skipped (editing a series):** when dates from today on were skipped (one occurrence deleted with "This"), a "Skipped" label (field label style) lists them under Starts and Ends, one row each: the date ("Fri, Nov 27", 15px `--text`) on the left and a "Bring back" secondary button on the right, rows 6px apart. Bring back takes the row out, and saving creates that date again. A hint under the list: "Deleting one date skips it. A date you bring back comes back when you save." Without skipped dates the label and list don't show.
- **While repeating, the preset's own dates hide:** Exact time, Any time on a day and Time range on a day lose their Date, and Before a deadline keeps only its due time. Each occurrence's date fills them in.
- **Summary line:** the preset panel's line describes the series instead: "Every Tue and Fri, 8:00 to 9:00am, from Tue, Nov 17", "Each of Mon, Tue, Wed, Thu and Fri, every week, 6:00 to 8:00pm, from Mon, Nov 16", "Due every Wed at 5:00pm, from Tue, Nov 17 until Wed, Dec 16".
- **Errors**, at their field like the others:
  - "Pick at least one day to repeat on."
  - "Use a whole number of 1 or more."
  - "A repeating item can't start in the past." (A days item may start any day of this week.)
  - "The end date is before the start date."
  - "Pick a due time." (Before a deadline)
- **Adding:** the series re-plans every week from this one on, like a work frame, so it can take a few seconds. A week that would stop fitting refuses it, with the server's message in the banner.
- **Editing a one-off item:** the Repeats field shows too, on Never. Picking Weekly or Daily and saving turns the item into a repeating item, with the item as its first date: it keeps its sessions, and done work stays. Starts begins on the item's own date (its day, its due date, or its week's Monday), which may have passed; only a different start has to lie ahead. If the item already started, or the repeat days don't include its date, it stays exactly as it is and the series continues on its own days.

### Details popover

- **Repeats line:** an occurrence of a series adds a line under the kind line, same style (12px `--text-muted`): "Repeats every Tue and Fri", "Repeats every week", "Repeats every 2 weeks on Tue", "Repeats every day", plus " until Fri, Dec 18" when it ends.
- **Edit:** for an occurrence, Edit swaps the actions row for a choice row, like the delete confirm: "Edit which?" (13px / 600), then "This changes only this date. All changes every date ahead, and today's if it isn't checked in." (12px `--text-muted`), and three secondary buttons: "Cancel", "This", "All". The row wraps when the buttons don't fit. Focus moves to Cancel.
  - **This** opens the normal edit dialog for that date, without the Repeats field. A date edited this way keeps its changes when the series is edited later.
  - **All** opens the dialog as "Edit repeating item", with the Repeats field (no Never) and the series' fields. Saving rebuilds every date that hasn't started, except ones edited on their own. A fixed event's date from today on that started but isn't checked in moves too, when its new time still ends after now (Milestone 9). Other past dates stay as they were. A start date that has passed can stay; only a changed start has to lie ahead.
- **Delete:** for an occurrence, "Delete item" asks "Delete which?" with "This skips only Fri, Nov 27. All stops it repeating: dates that haven't started go, and past ones stay." The buttons are "Cancel", "This" and "All", the last two styled like Delete (`--attention-strong`). The one pressed reads "Deleting..." and all three are disabled while it runs. Everything else (errors, closing while it runs, a 404) works as for deleting an item.

## Settings (Milestone 5 as Frames and rules; renamed Dec 10)

A page where work frames and rules (constraints) are viewed, added, edited and deleted, and the account (see Signing in, Account). Until Milestone 5 frames and rules could only be changed in a week file and re-imported. It adds no libraries.

### Tab and page

- **Tab:** "Settings", the last top-bar tab, styled like the others (see Page layout). The page is chosen by a `view=settings` URL param next to `week=`, so the browser's back button works and going back to Week returns to the same week. `view=rules`, its address before the rename, still opens it, so old links keep working. No router library: `App` reads the param and renders one page or the other. On a phone it's reached from the gear on each page's title row (see Phone layout).
- **Top bar:** the "New item" button shows only on the Week page.
- **Coming back to Week:** the Week page fetches its week again every time it is shown, so it always shows the plan made after the last save here.
- **Title row:** eyebrow "Your planner", page title "Settings" (Space Grotesk 28px / 600). No week arrows: frames and rules apply to every week.
- **Groups:** headings split the page into "Frames and rules" (the Work frames and Rules sections below), "Account" after it (see Signing in), and "Notifications" last (see Notifications). Each heading is Space Grotesk 18px / 600 `--text`, a size up from the 13px section labels under it, with 16px to its first section.
- **Column:** the headings and sections stack in one column, at most 720px wide, left-aligned inside the content area, with a 32px gap between them. Wider rows would put the row text far from its chevron.
- **Loading:** while the page loads, each section shows its header and a card with one 56px row reading "Loading..." in 13px `--text-muted`. If loading fails, the page attention banner shows "Couldn't load frames and rules" with the server's message.

### Section header

Each section starts with a header row: on the left, the section label (13px / 600, `--text-muted`) with a one-line description under it (12px, `--text-muted`, 2px gap). On the right, its add button. The two sides are aligned to their bottom edge, with 10px between the header and the card.

| Section | Label | Description | Add button |
| --- | --- | --- | --- |
| 1 | Work frames | Times when flexible work may be placed, every week. | Add frame |
| 2 | Rules | Limits and wishes the planner follows when it places work. | Add rule |

- **Add buttons:** secondary buttons (44px tall), with an 18px plus icon (stroke `--text`, stroke-width 2, round caps) 6px before the text. Secondary, not primary, so the green "New item" stays the one main action in the app.

### List rows

Each section's rows sit in one card (`--surface`, 1px `--border`, radius `--radius-card`), like the Unscheduled list.

- **Row:** a `<button>` the full width of the card, at least 56px tall, 12px 14px padding, a 1px `--divider` between rows, no background. Text is left-aligned. An 18px chevron pointing right (stroke `--text-muted`) sits at the right end, vertically centered, with 12px before it. Hover gives the row an `--surface-sunken` background. Clicking it, or Enter or Space, opens the edit dialog.
- **Title line:** 15px / 600, `--text`. It wraps instead of being cut off, since a rule's whole meaning is in it.
- **Detail line:** 12px, `--text-muted`, 2px under the title. Parts are joined with " · ".
- **Accessible name:** the row's text plus "Edit", as in `aria-label="Edit work frame Weekdays, Mon to Fri, 9:00am to 6:00pm"`.

**Work frame rows**

- Title: the frame's name, "Weekdays".
- Detail: its days and times, "Mon to Fri · 9:00am to 6:00pm". An overnight frame adds "(ends the next day)": "Fri · 10:00pm to 1:00am (ends the next day)".
- Order: by the first weekday, then start time.

**Rule rows**

- Title: the rule as one sentence, the same text as the dialog's summary line (see Summary lines). For example:
  - "At most 2h on weekends"
  - "Gym: prefer 4:00 to 6:00pm on weekdays, 12:00 to 2:00pm on weekends"
  - "Read for seminar: avoid 9:00am to 12:00pm on weekdays"
  - "Gym: at least 1 day between sessions"
- Detail: the kind, then how strictly it's kept, then where it came from if imported: "Daily limit · Always kept", "Time preference · A wish", "Rest days · A wish · From 2026-11-16.toml". The file name is the only sign of an import, kept quiet like the Item details popover's.
- Order: daily limits first, then time preferences, then rest days. Within a kind, in the order they were added.

**Days and times in text**

- A frame row lists days compactly: three or more days in a row read "Mon to Fri", two read "Sat and Sun", and anything else is a list, "Mon, Wed, Fri". All seven read "Every day".
- A rule sentence uses words where they fit: Mon to Fri is "weekdays", Sat and Sun is "weekends", and all seven is "every day". Other sets use the frame form after "on": "on Mon, Wed, Fri".
- Times follow the Principles: "4:00 to 6:00pm", "9:00am to 12:00pm".
- Rule targets: one or two names are listed ("Gym", "Gym, Read for seminar"), three or more read "Gym and 2 more". Every item reads "Every item". A series shows its title once, without dates.

**Empty states**

The card holds one 56px row of 13px `--text-muted` text, not a button:

- Work frames: "No work frames. Items without their own times can't be placed until you add one."
- Rules: "No rules yet. The planner only uses your work frames and each item's times."

### Dialogs: shared parts

Adding or editing a frame or a rule opens a dialog built exactly like the Add item dialog: the same `<dialog>` with `showModal()`, `--scrim` backdrop, 480px box on `--bg`, the fixed header with "Cancel", a centered title and the primary button, the scrolling body with a 16px gap, the field and label styles, the time pairs, the weekday picker and the summary line. Only what differs is described below.

| | Frame | Rule |
| --- | --- | --- |
| Title, adding | New frame | New rule |
| Title, editing | Edit frame | Edit daily limit / Edit time preference / Edit rest days |
| Primary button | Add, or Save when editing | Add, or Save when editing |
| Focus on open | Name | Adding: the selected kind row. Editing: the first field |

- **Imported rules:** editing a rule from a week file shows a 12px `--text-muted` line at the top of the body: "From 2026-11-16.toml. Importing that file again with --replace undoes this edit."
- **Delete (editing only):** a "Delete frame" or "Delete rule" button at the bottom of the body, left-aligned, separated from the fields above by a 1px `--divider` and 8px of space. It is a secondary button with `--attention-strong` text and border. See Deleting.

### Frame dialog fields, in this order

1. **Name:** a text input, required, with the placeholder "Weekdays".
2. **Days:** the label "Days", then the weekday picker (seven segmented buttons, Mon to Sun). At least one is required.
3. **Time:** the label "Time", then the start "to" end pair. An end earlier than the start crosses midnight. Each picked day is the day the frame starts on, so "Fri, 10:00pm to 1:00am" ends early Saturday.
4. **Summary line:** "The planner sees: Mon to Fri, 9:00am to 6:00pm, 9h each day (45h a week)". Overnight adds "(ends the next day)" after the times. It leaves out the hours until both times are valid.

Overlapping frames are allowed: their times merge, as they do today. Nothing warns about it.

### Rule dialog fields, in this order

1. **Kind** (adding only): a label "Kind", then a radio group in a card, styled like the Flexibility card. Each row is two lines and at least 60px tall: the kind's name (15px / 500, 600 when selected) and a 12px `--text-muted` line under it. The selected row gets `--accent-tint` and the 18px `--accent` check. Unlike Flexibility, the kind's fields go below the card, not in a panel inside it, because they are too tall to nest. Changing kind keeps the targets you picked.

   | Kind | Second line |
   | --- | --- |
   | Daily limit | Always kept. Caps scheduled time on chosen days. |
   | Time preference | A wish. Prefer or avoid times of day. |
   | Rest days | A wish. Leaves free days between sessions. |

   Default: Time preference, the most common one. When editing, the kind can't change; the dialog title names it instead, and to change kind you delete the rule and add another.

2. **The kind's fields:**

   **Daily limit**
   - "At most": a length picker like Estimate, up to 24 h, required. The "Planned as" line applies, rounding down.
   - "On these days": the weekday picker, required.
   - Hint under the picker, 12px `--text-muted`: "Everything on those days counts, fixed events too." A daily limit has no targets, since it counts the whole day.

   **Time preference**
   - "Prefer or avoid": a two-button segmented choice, "Prefer" and "Avoid", filling the row. Default Prefer.
   - "Times": one card per range (`--surface`, 1px `--border`, radius `--radius-input`, 12px 14px padding, a 10px gap inside, 8px between cards). Each card holds the weekday picker, then the start "to" end pair. When there is more than one range, each card's top right has a "Remove" text button (13px / 500, `--text-muted`, 44px tall, no background) on a row with "Range 1", "Range 2" (12px / 600, `--text-muted`) on the left.
   - "Add another range": a text button under the cards, 15px / 600, `--accent`, 44px tall, with the 18px plus icon in `--accent`. Up to 6 ranges; at 6 it hides.
   - Hint, 12px `--text-muted`: "Prefer: work is placed in these times when it can. Avoid: kept out of them when it can. A wish, never a promise."
   - Then **Applies to** (see Target picker).

   **Rest days**
   - "Free days between sessions": a number input (`type="number"`, `inputmode="numeric"`), 120px wide, min 1, max 6, default 1.
   - Hint, 12px `--text-muted`: "Same-day sessions count as too close. A wish: the planner breaks it before it misses a deadline."
   - Then **Applies to**.

3. **Summary line:** the last thing in the body before Delete. "The planner sees:" and then the rule's sentence, the same text the row will show: "The planner sees: Gym: prefer 4:00 to 6:00pm on weekdays, 12:00 to 2:00pm on weekends". It updates as you type and leaves out parts that aren't valid yet.

### Target picker ("Applies to")

- **Label:** "Applies to".
- **Choice:** a two-button segmented choice, "Every item" and "Chosen items", filling the row. Default for a new rule: Chosen items. "Every item" sends no item or series ids, which the PRD defines as every item. It is a separate choice, not "pick nothing", so an empty list never means everything by accident.
- **The list** (Chosen items only), under the choice with 8px between:
  - A filter text input, placeholder "Filter items", 44px tall (a smaller text input, otherwise the same style).
  - A card (`--surface`, 1px `--border`, radius `--radius-input`) that scrolls inside itself, at most 264px tall (six rows). Wheel scrolling stays inside it.
  - Each row is a checkbox `<label>`, at least 44px tall, 14px side padding, a 1px `--divider` between rows: a 20px square box (radius 6px, 2px `--checkbox-border`, filled `--accent` with a white check when picked), 12px gap, then the title (15px) with a second line (12px `--text-muted`) saying what it is: "Repeats weekly" for a series, or the item's week, "Nov 16 to 22", for a one-off.
  - Series come first, then one-off items, each alphabetical. Picked ones stay where they are, so rows don't jump while you pick.
  - Picking a series covers every one of its weeks. A one-off item is covered only for its own week, and that's what its second line warns about.
  - The filter matches titles, case-insensitive. No match: one 44px row, "No items match "xyz"." in 13px `--text-muted`.
  - Above the card, right-aligned, 12px `--text-muted`: "2 picked", or nothing when none are.
- **Targets that no longer exist:** the server drops deleted items from rules (see the PRD), so the picker never shows a missing one.

### Validation messages

Shown under their field in 12px `--attention-strong`, with the field's border in `--attention-strong`, exactly as in the Add item dialog. Pressing Add or Save with errors sends nothing; the first error scrolls into view and gets focus.

- Name empty: "Give it a name, like Weekdays."
- No weekday picked: "Pick at least one day."
- Start equals end: "Start and end can't be the same time."
- A time missing: "Pick a start and an end time."
- Daily limit left at 0 h 0 min: "Pick a length longer than 0 min."
- Daily limit over 24h: "A day only has 24h."
- Rest days not a whole number from 1 to 6: "Use a whole number of days from 1 to 6."
- Chosen items with none picked: "Pick at least one item, or choose Every item."

### Saving

- **While saving:** the primary button reads "Adding..." or "Saving...", and the whole form is disabled. Saving re-plans every planned week from this one on, since frames and rules apply to all of them. That usually takes a few seconds, more than adding an item, because several weeks re-plan.
- **What can be refused:** frames and daily limits are hard, so a change that makes a week stop fitting is refused, all or nothing, and nothing changes. A week that already didn't fit before the change doesn't count against it. Time preferences and rest days are wishes and are never refused for fit.
- **Refused:** the attention banner at the top of the body, titled "Couldn't save it", with the server's message as the body: "Nothing changed: the week of Nov 16 to 22 wouldn't fit. 6h of work doesn't fit before Wed 11:59pm." The body scrolls to the top so the banner shows. Everything you typed stays, so you can loosen it and try again.
- **Other server errors:** the same banner, with the server's message.
- **Done:** the dialog closes and the list shows the change. Focus goes to the saved row (a new row when adding). Nothing else on the page changes. The Week tab shows the new plan when you go back.

### Deleting

- **Confirming:** pressing "Delete frame" or "Delete rule" swaps that button, in place, for a confirm row, as the Item details popover does: the question (13px / 600 `--text`), "Delete this frame?" or "Delete this rule?", a 12px `--text-muted` line saying what follows, then "Cancel" (secondary) and "Delete" (secondary, `--attention-strong` text and border), right-aligned. Focus moves to "Cancel".
  - Frame: "Items without their own times stop using it, every week."
  - Rule: "The planner stops following it, every week."
  - Imported rule: "Importing 2026-11-16.toml again with --replace brings it back."
- **While deleting:** "Delete" reads "Deleting...", and the confirm row and the header buttons are disabled.
- **Refused:** deleting a frame can make a week stop fitting (less time to place work in). Then the confirm row stays, and a 12px `--attention-strong` line under it gives the server's message: "Nothing changed: the week of Nov 16 to 22 wouldn't fit. ..." Deleting a rule is never refused for fit.
- **Done:** the dialog closes, the row is gone, and focus goes to the section's add button.

### Narrow screens

Under 600px: the content's side padding drops to 16px, the section header stacks (the add button goes under the description, full width), and dialogs follow the Add item dialog's narrow rules. The weekday picker's buttons shrink to fit (the 44px height stays).

## Signing in (Milestone 11d)

Every page needs a signed-in account (Supabase Auth, Google only). `AuthGate.tsx` shows the sign-in screen while signed out and the app once signed in; nothing shows while it reads the saved session (a moment, no network).

### Sign-in screen

- **Card:** centered on the `--bg` page (vertically too), at most 400px wide (full width minus 40px on a phone, inside the safe areas), `--surface`, 1px `--border`, radius `--radius-card`, 24px padding, 12px gaps.
- **Content, in order:** eyebrow "MyCal" over the page title "Sign in" (Space Grotesk 28px / 600, the title block's 2px gap); "Your schedule on every device." (15px `--text-muted`); a notice when there is one (13px / 600 `--text`); then "Continue with Google", a full-width secondary button with 8px more above it. Text only: no Google logo (no icon packs, and the logo has its own usage rules).
- **Notice:** the sentence the server gave when it refused the page's token ("This account was deleted. Sign in again to start a new one.", "Sign in to see your schedule."), or "Your account and everything in it were deleted." after deleting it here.
- **Pressing it:** reads "Opening Google..." and is disabled until the browser leaves for Google's page. Google always shows its account picker there (with "Use another account"), even when the browser is still signed in to Google, so after Sign out you can come back as a different account. If Supabase refuses before that, its message shows under the button in 12px `--attention-strong`, and the button comes back.
- **Not set up:** without `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` in `web/.env.local` there's no button, only "Sign-in isn't set up: add VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY to web/.env.local." in 12px `--attention-strong`.

### Account (on Settings)

The second group on Settings, under "Frames and rules", with the same 18px Space Grotesk heading, "Account".

- **Card:** one card (`--surface`, 1px `--border`, radius `--radius-card`, 14px 16px padding, 12px gaps): "Signed in as" and the email (15px, the email 600; a long email wraps), then a "Sign out" secondary button, then a 1px `--divider` with 16px above it and the "Delete account" button under it (secondary, `--attention-strong` text and border), as a dialog's Delete button sits.
- **Sign out:** reads "Signing out..." while it runs, then the sign-in screen shows. It signs this device out only.
- **Delete account:** swaps in place for the confirm row, styled like the other delete confirms (see Settings, Deleting): "Delete your account and everything in it?" (13px / 600) over "This can't be undone." (12px `--text-muted`), then "Cancel" (secondary) and "Delete" (secondary, `--attention-strong` text and border). Focus moves to "Cancel". While deleting, "Delete" reads "Deleting..." and every button in the card is disabled. Done: the sign-in screen shows with "Your account and everything in it were deleted."
- **Refused:** if the deletion itself fails, nothing was removed: the confirm row stays and the server's message shows under it in 12px `--attention-strong`. If only the Supabase login couldn't be deleted yet (202), the data is gone and the sign-in screen shows as for Done; the server removes the login within minutes.

### Leaving

Every way out (Sign out, deleting the account, the server refusing the token) clears the cached weeks and unmounts the app, which drops every form it held, the dialogs' drafts for Back to edit included (they live only in memory), so nothing typed is left on the device for the next person. The app is keyed by the account, so signing in as someone else starts fresh.

iOS's back swipe can show a page from memory as it was, such as the sign-in screen from before going to Google. A page restored that way reloads, so Back shows the app as it is now, never a stale sign-in screen.

Sign out and Delete account also turn this device's notifications off (see Notifications). The server refusing the token doesn't: an expired session on your own phone shouldn't quietly stop check-ins.

## Notifications (Milestone 11e)

A notification when a checkable session ends, so the check-in doesn't wait for the app to be opened. Each device turns them on for itself; the server keeps one subscription per device, and a device belongs to one account at a time.

- **Banner:** in the installed app only (opened from the Home Screen; iOS has no Web Push in a Safari tab), while notifications are off on the device and until "Not now" hides it on that device. It sits where the old spike banner sat (under the top safe area on a phone). Text: "Check-in notifications" (banner title) over "Get a notification when a session ends, so you can check in." (banner body). On the right, wrapping under the text when narrow: "Not now" (secondary) and "Enable notifications" (primary), 8px apart. Enable asks for permission (iOS only shows the prompt for a tap), subscribes and saves; it reads "Turning on..." meanwhile. If it fails, the body shows why and the button reads "Try again". Once on, the banner goes.
- **Settings group:** "Notifications", the last group, with the same heading and a card like Account's. One line (15px) for where the device stands, and a secondary button where it can change:
  - On: "On for this device: you get a notification when a session ends." and "Turn off".
  - Off: "Off for this device. Turn them on to get a notification when a session ends." and "Turn on".
  - Blocked (permission refused): "Notifications are blocked for MyCal. Allow them in your device settings, then come back." No button: only the device's settings can undo it.
  - No Web Push here (a Safari tab on an iPhone): "Add MyCal to your Home Screen to get notifications." No button.
  - The buttons read "Turning on..." or "Turning off..." while they run; a failure shows under the line in 12px `--attention-strong`.
- **The notification:** "Check in: <title>" over "Ended 9:55am. How did it go?". Its tag is the session, so the same session never shows twice on a device.
- **A subtask's session (Part B)** also gets two buttons where the platform shows them (Chrome and Android; not iOS): "Done" and "Finished the whole subtask". A button opens the app like a tap, with the choice in the link (`&do=done` or `&do=finish`), and the app carries it out instead of opening the check-in: Yes for the session, and with Finished its subtask done and its sessions ahead removed. It's a check-off like any other, so the check-off bar shows Undo and any freed time. If it fails, a page banner "Couldn't check it off" says why and the check-in opens. On a session already answered, or counted as unanswered, a button acts like a plain tap.
- **Closing settled ones:** each time the app refreshes its check-ins (every minute, and when it comes to the front), it closes any check-in notification whose session no longer waits for an answer: answered here or elsewhere, or settled by a check-off (its subtask finished, say).
- **Tapping it:** opens Week on the session's week, then that session's check-in screen with the "‹ Week" back link, as Check in from the banner does. The address drops `check-in` once it's handled, so Back or a reload doesn't open it again. With the app already open, it opens in place, without a reload. The service worker also keeps the tapped link for 15 minutes, and the app looks for it at startup and each time it comes to the front, so it opens even when iOS brings a suspended app forward as it was, ignoring the link's address.
  - **Not answered yet, or counted as unanswered by the 4-hour rule:** the check-in opens, so it can be answered late, as Today's dashed circle allows.
  - **Answered by hand** (done, partly or not done): no screen; a neutral page banner (`--surface`, 1px `--border`, the body in `--text-muted`, dismissable), not the orange one, since nothing needs you: "Already checked in" / "You answered this session already."
  - **No longer on the schedule:** the same neutral banner: "Nothing to check in" / "That session isn't on your schedule any more."
  - **A new plan waiting:** the week shows it as usual (check-ins are blocked while it waits), and the check-in opens once it's accepted or discarded.
  - **Signed out:** the sign-in screen shows; the session is kept (the worker's tapped link, and for this tab in sessionStorage) and opens after signing in, since Google returns to the bare page address.
- **Signing in as someone else on the device:** the subscription is remembered with the account it was saved for. If a different account signs in while one is still there (the last session expired instead of signing out), it is replaced with a fresh one for the new account, without a prompt, so one account's check-ins never reach another's screen.

## Today view (Milestone 10)

The prototype's Today screen, adapted from a phone to the desktop page. It shows the day as a list, ticks sessions off, and fills a daily bar.

- **Tab and URL:** "Today", the first tab, at `?view=today`. With no `view` param the page still opens on Week, so old links keep working.
- **Day:** today in the planner's timezone, from this week's data. The page loads this week itself, so it shows today whichever week the Week page is on. Coming back to Week reloads the viewed week.
- **Title row:** eyebrow "Today", page title the whole date, "Tuesday, Nov 17". No arrows: it is always today.
- **Column:** at most 720px wide, left-aligned, with a 16px gap. In order: any banners, the progress card, the check-in banner (as on the Week page), then "Schedule".
- **Progress card:** `--surface`, 1px `--border`, radius `--radius-card`, 14px 16px padding, a 10px gap. The label (15px / 600) then the progress bar (see Controls). The label is "2 of 5 sessions done", "All 5 sessions done", "Today's session is done", or "Nothing to check off today" (with no bar). It counts today's checkable sessions; partly done ones don't count as done, and sessions without check-ins aren't counted.
- **Rows:** one per block that starts today, in start order, 8px apart. On the left, a 64px time column: the start (13px / 600) over the end (12px `--text-muted`). On the right, the block: at least 64px tall, radius `--radius-input`, 6px 4px 6px 14px padding, colored like its kind in the grid (Fixed, Placed, Done crossed out, Missed dashed). Its title (15px / 600, one line with an ellipsis) over a 12px line: "Fixed", "1h", "Session 2 of 4 · 1h", "Partly done: 30m of 1h", "Missed", "No answer".
- **The circle** (see Controls) at the right of a checkable block:
  - **Not answered:** an empty circle. Clicking it marks the block done, the same as a check-in Yes, and saves right away. A work session can be ticked any time today, even before it starts: it then moves to end at the last slot boundary at or before now, keeping its length, so its planned spot frees up for the rest of the day. A fixed event's circle is disabled (at 45% opacity, tooltip "You can check it off once it starts") until it starts.
  - **Done or partly done:** the filled check. **Missed or no answer:** a dashed 24px ring. Either opens the check-in dialog to change the answer.
  - Blocks without check-ins have no circle.
- **The rest of the card** (Dec 10): clicking anywhere else on a checkable block's card opens the check-in (Check in when not answered, Change answer when it is), once the block has started, as the Week popover offers it. Before it starts, only the circle does anything. The card dims to 70% while pressed. The circle and the card are separate targets: the circle above, a clear full-card button below it.
- **A new plan waiting:** check-ins and circles are disabled, and a banner says "A new plan is waiting" / "Accept or discard it on the Week page before checking things off.", with a "Go to Week" secondary button.
- **Errors:** a failed tick shows the attention banner "Couldn't mark Essay done" with the server's sentence and a close button.
- **Empty day:** a card with one row, "Nothing planned today."

## Projects (Milestone 10)

The prototype's Project screen, adapted to the desktop page. A project is work split into subtasks that share one deadline.

- **Tab and URL:** "Projects", third in the bar, at `?view=projects`. "New project" (primary button) sits at the right of the top bar, like New item on the Week page.
- **List:** at most 720px wide, one card per project, soonest due first, 12px apart. Each card is a button (`--surface`, 1px `--border`, radius `--radius-card`, 14px 16px padding, `--surface-sunken` on hover) that opens the project. It shows the title (15px / 600) with "Due Fri, Nov 20, 5:00pm" under it (12px `--text-muted`), a status pill on the right, then the progress row: "1 of 4 subtasks done" (14px / 600) with "1h of 6h" (12px `--text-muted`) on the right, and the progress bar (see Controls), which fills by minutes done of all the work, each subtask counted up to its own estimate (all of it once done, never more for time logged past it). An at-risk project adds "Some of its work doesn't fit before it's due." in `--attention-text` (or "Some of its work isn't placed: a session was skipped." when that's the only reason), and an overdue one "It was due Fri, Nov 20 and isn't done."
- **Status pill** (12px / 600, radius `--radius-pill`, 4px 10px padding): "On track" (`--accent-tint`, `--accent` text), "At risk" when some of its work didn't fit before it's due (`--attention-strong`, white text: it needs you), "Overdue" when its deadline has passed and some subtask isn't done (Dec 12; styled like At risk, and it wins over it), "Done" when every subtask is (`--accent`, white text), even past its deadline.
- **Empty:** a card with one row, "No projects yet. A project is work split into subtasks that share one deadline."
- **A project:** the title row has an "All projects" back link (13px / 500 `--text-muted`, with a left chevron) as its eyebrow, the project's title, and an "Edit project" secondary button on the right. Then the same card, not clickable, and "Subtasks" (", in order" when In order is on) over a list card, one 56px row per subtask in order: a done check or an empty circle (as on Today, but not buttons), the title (crossed out when done), a line under it, and its length on the right (13px / 600 `--text-muted`), or "30m of 2h" once some is done. The line says "Done", a session that ended without a check-in ("Check in: Thu 2:00pm", its start; the earliest if several wait), its next session ("Thu 2:00pm", with " · placed by you" when locked), what didn't fit ("1h won't fit before Fri 5pm", in `--attention-text`), or "Not placed yet"; a subtask with missed time answered Skip says "1h not placed yet" in `--attention-text` instead (after its next session, "Thu 2:00pm · 1h not placed yet"), since that time is never placed again on its own. "Due Wed, Nov 18, 12:00pm · " goes in front for one due before the project, which becomes "Was due Wed, Nov 18, 12:00pm · " and turns the whole line `--attention-text` once that has passed and it isn't done.
  - **Opening a check-in from a subtask** (Dec 12): a subtask with a session to answer is a button over its whole row, circle included (label "Check in on Design", `--surface-sunken` on hover, a 2px `--accent` focus ring inside its edge, disabled while a new plan waits). It opens that session's check-in the way a tapped notification does: the page switches to Week, on that session's week, and the check-in opens there. The session is the earliest waiting for its check-in, else the latest the 4-hour rule counted as unanswered, to answer late. A subtask with neither stays plain. Its circle is its own button over the row (see Checking off).
- **Dialog:** "New project" or "Edit project", built like the Add item dialog. Primary button "Add" or "Save" ("Planning..."). Fields in order:
  1. **Title**, placeholder "Lab report".
  2. **Due**: date and time, as in Add item's "before a deadline". Hint: "Every subtask is planned before this."
  3. **Subtasks**: one row each, in order: a title input, a 184px length picker for its estimate, then three 32px icon buttons: move up, move down, remove. "Add subtask" (secondary, with a plus) adds an empty row. On a phone the title takes its own line, with the picker and buttons under it. Editing adds the hint "Removing a subtask deletes it. Sessions it already had stay as a record."
     Under each row, a line of two 13px text buttons (Dec 12), each opening its fields in place on that line (wrapping on a narrow screen), so a row stays one line until you use them:
     - **Split into sessions** opens "Sessions [shortest] to [longest]" (two 184px length pickers, 30m and 2h to start) and "One session" to close it again. Split, the planner picks how many sessions and how long each is, within those lengths, all before the subtask is due. Closed, it is one session. The lengths are kept while it's closed, so opening it again brings them back.
     - **Set its own due date** opens "Due [date] [time]", starting at the project's due date and time, and "With the project" to close it. Closed, the subtask is due with the project.
     A row that has a longest session but isn't split (set through Edit on one of its sessions) shows "Split into sessions" closed and keeps that longest session when saved.
  4. **In order** switch: "Each subtask starts after the one above it ends." Off by default.
  5. The total, "6h in all", as the summary line.
  6. Editing: "Delete project" with a confirm step: "Delete Lab report?" / "Its subtasks and their sessions ahead go. Sessions that already happened stay as a record."
- **Errors:** "Give the project a title.", "Pick a due date and time.", "That deadline has already passed.", "Add at least one subtask.", and under a row, "Give it a title.", "Pick a length longer than 0 min." (the estimate or a session length), "The shortest session can't be longer than the longest.", "Pick a due date and time.", "A subtask can't be due after its project." and "That deadline has already passed.". A refusal from the server shows in the banner at the top of the body.
- **Saving:** the whole project goes as one change, so it comes back as one new plan. The page switches to Week, where the compare view shows it to accept or discard. While a new plan waits, New project and Edit project are disabled and a banner says "A new plan is waiting" / "Accept or discard it on the Week page before changing projects."
- **Elsewhere:** a subtask's details popover adds "Part of Lab report", and its Today row reads "Lab report · 2h". A subtask is changed or deleted alone through its popover like any item.

## Checking off (Part B, Dec 12)

Completion lives on sessions and subtasks. A check-off saves at once with no new plan; it frees time and asks whether to fill it.

- **A subtask's circle** (Projects): a 44px button (the 24px ring, or the done check) above the row's check-in cover. "Mark Design done" marks the whole subtask done: its sessions ahead go, and its line says "Done Thu, Dec 10". On a subtask marked done, "Uncheck Design" takes it back, and its work comes back as a new plan on the Week page; Discard keeps it done. A subtask done only by its sessions (no date) can't be unchecked here (tooltip "Uncheck its sessions on the Week page"). Disabled while a new plan waits or a check-off is saving.
- **Log time** (Projects): a 13px text button before an open subtask's length. It opens a row under it on `--surface-sunken`: "Time worked on Design", an 8em text field (placeholder "30m", read like a length: "30m", "1h 15m", "90"), Log ("Logging...") and Cancel. A length it can't read says "Enter the time worked, like 30m or 1h 15m." under it. The subtask's sessions ahead shrink to the work left, and its line adds " · Logged 30m". Logged time isn't drawn on the week.
- **A session ahead** (Week popover): "Mark done" (full width, like Check in) on a planned session that hasn't started and can be checked off now (any session ahead of a subtask; for other work, one later today). It moves back to when the work was likely done. On Today, a later session's circle does the same, as before.
- **Coming up** (Today): under Schedule, a section "Coming up" lists the subtask sessions on later days of this week and next, in time order, as Today rows with the day and start in the time column ("Thu" over "2:00pm") and an open circle ("Mark Build done") that checks it off. Left out when there are none.
- **A session marked done** (Week popover): "Uncheck". Checked off early, it goes, and its work is planned again; done at its own time, it waits for its check-in again while that is open (4 hours after it ends), so a mis-tap records nothing, else it counts as missed. When its work is planned again, that is a new plan; Discard keeps the session done.
- **A session checked off early** (Week popover): the kind line reads "Done early" in place of who placed it, and never "Already started".
- **Where a new plan opens**: a change that comes back as a new plan and moves nothing in the week on screen (unchecking a session in another week, say) opens the first week it does change, and the address shows that week. A new plan also closes the check-off bar, since Undo can't run while one waits.
- **The check-off bar**: a card (`--surface`, 1px `--border`, radius `--radius-card`, no shadow), fixed 24px above the bottom center at up to 440px wide; on a phone it sits in the dock above the tab bar, 8px in from the sides. The first line says what was saved ("Marked Design done", "Checked off Build", "Logged 30m on Build", 14px) with Undo (a text button in `--accent`, 600; "Undoing...") and a × to dismiss. Alone, it goes after 8 seconds. When the check-off freed time, a second part says so in plain words, for someone who doesn't know the planner: "That frees up 1h on Sat at 2:00pm. Move your next Write up session into it?" ("That frees up 3h: Sat at 2:00pm and 1 other time." when the time is in several places), with "Move it there" ("Moving...") and "Keep it free" (both secondary buttons). The session offered is the project's next subtask with a session after that time; when there is none, it says only "That frees up 1h on Sat at 2:00pm." with an "OK" button. It stays until answered or dismissed. Move it there moves that session into the freed time and locks it; when other sessions move too, it comes back as a new plan on the Week page. An error (say "It's too late to undo that. Uncheck it instead.") shows under it in the field-error style.

## Phone layout (between Milestone 11 steps a and b)

The prototype's phone screens (Today, Check-in, Project), for the installed app on an iPhone. It restyles what exists, in the same tokens, fonts and cards. Desktop doesn't change.

- **Breakpoint:** 640px wide or less, the same width as the narrow rules above for the top bar, content and dialogs. CSS does the layout in one "Phone layout" section at the end of `index.css`. Markup only differs where it has to, through `usePhone()` (`src/usePhone.ts`, the same query). A test keeps the two widths the same.
- **Safe areas:** the viewport has `viewport-fit=cover`. Content pads by `env(safe-area-inset-*)`, so nothing sits under the notch, the status bar or the home indicator. The status bar style is `default` (dark text on a light bar). `black-translucent` would put white text on the off-white page. `theme-color` is the page background. Whether the installed iOS app uses it, and whether a seam shows between the status bar and the page, is checked on the iPhone.
- **Content:** 20px side padding (or the safe area, if wider), 32px plus the top safe area above, and room below for the tab bar. The top is 32px, not 20px, because iOS blurs a band under the status bar in the installed app, and a title inside it looks out of focus.
- **Taps:** Safari's grey tap box is off (`-webkit-tap-highlight-color: transparent` in `tokens.css`). On touch screens, a pressed button or link dims to 70% opacity instead (not a block being dragged).
- **Pages side by side** (Dec 10, `Pager.tsx`): Today, Week and Projects sit in one horizontal strip, one screen wide each and all rendered, like pages laid out in a row. The strip is a native horizontal scroller that snaps to each page (`scroll-snap-type: x mandatory`, `scroll-snap-stop: always` so a hard flick can't skip Week, no scroll bar). The screen shows one page; the strip scrolls to show another. Each page scrolls up and down on its own, keeping its place. Pages off screen are `inert` (no focus, taps or screen reader). Settings isn't in the strip: it shows on its own, over nothing. Today and Projects load again each time they're shown (they stay mounted now), showing what they had until the fresh data comes in. Desktop shows one page at a time, as before.
- **Swiping:** a sideways swipe scrolls the strip: leftward to the next page, rightward to the one before, no wrapping. The tab bar stays put.
  - **iOS runs it**, like scrolling up and down, so it keeps up with a 120Hz screen. (A swipe driven by touch events in JavaScript ran at about 60fps on the iPhone, since Safari delivers those at about 60Hz.) No app code runs during the swipe. iOS decides where it lands: the nearest page when let go slowly, the next one on a flick, with its own bounce past the first and last page. A touch locks to one direction, so scrolling a page up and down never moves the strip.
  - **The page shown follows at once:** as soon as the strip is past halfway to a page, that page is the one shown, so the tab bar and the address change mid-swipe, not once the strip comes to rest (which read as delayed). Swiping back before letting go switches them back.
  - **Tabs** scroll the strip to their page with the browser's smooth scroll (at once with Reduce Motion on); the pages passed on the way aren't shown. Opening the app on a page starts there with no scroll.
  - **No history on a phone:** a page change or a week arrow replaces the address instead of adding a history entry. With history to go back to, iOS turns a swipe from the screen's left edge into Back, with its own page animation on top of the strip. Desktop keeps history for Back and Forward.
  - **Not swiping:** the strip stops scrolling sideways while a dialog or popover is open (they sit inside a page, so a sideways swipe on the check-in screen would scroll the strip instead of going back) and while a block is being long-press dragged on Week.
- **Top bar:** hidden. **Bottom tab bar** instead, fixed to the bottom: `--surface`, a 1px `--border` top edge, four equal items at least 56px tall, padded by the bottom safe area. Each item is a 24px icon (drawn inline in `src/icons.tsx`, 1.8px strokes in `currentColor`) over a 12px / 500 label: Today, Week, Projects, New. The lit item is `--accent` and 600. Settings lights the page it was opened from. New is a 22px `--accent` circle with a white plus, labeled in `--text`.
  - **New:** New project on Projects, New item on Week. On Today and Settings it switches to Week and opens New item there, since the dialog needs the loaded week and the new plan shows there anyway. Disabled, with the same tooltip, while a new plan waits.
  - **While a dialog is open** the bar is hidden, so it never sits on a dialog or floats above the keyboard.
- **Settings:** no tab. A 44px icon button with a gear (24px, six teeth on a ring around a 3px-radius hub, 2px strokes, drawn inline in `src/icons.tsx` like the bar's icons, in `--text-muted` like the bar's unlit icons, labelled "Settings") sits at the right of the title row on every page: before the week arrows on Week, and alone at the right on Today, Projects and a single project's page, so Settings is one tap away from anywhere. The title row doesn't wrap on a phone, so a long project title wraps instead of pushing the gear onto its own line. The Settings page's eyebrow becomes a back link naming the page it was opened from, "‹ Today", "‹ Week" or "‹ Projects" (as the check-in screen's back link does), which returns there; "‹ Week" when it was opened from its address.
  - **Swiping back** (Dec 10): a sideways swipe, either way, closes Settings like its back link, as on the check-in screen. Settings lies over the strip (under the tab bar), which stays on the page it was opened from, not tappable, so the swipe slides Settings off and shows that page under it. It's native scrolling, so iOS runs it at the screen's full rate: a see-through horizontal scroller holding a gap, the page and a gap, snapping to each and starting on the page; reaching a gap goes back, and letting go too soon snaps back. Settings scrolls up and down on its own. Not while a frame or rule dialog is open.
- **Week:** all 7 days fit the screen (my choice, Dec 10), so there is no sideways scrolling and the hour column never leaves view. On a 390px phone a day column is about 46px.
  - **Page:** 12px side padding, so the grid gets the room.
  - **Grid:** no minimum width, a 34px hour column (labels 10px, 4px from its edge), and a 56px day header row (weekday 11px, date in a 26px circle at 14px). The grid's scroller fills the screen down to the legend above the tab bar (at least 360px).
  - **Blocks:** 2px in from each side of the column (overlapping ones share the column from there, through the `--block-inset-left` and `--block-inset-right` variables), radius 6px, 2px 3px padding, top-aligned. Only the title shows, 11px / 600 with a 13px line height, wrapping over the whole card with hyphenation, never cut to one line. The time ("9:00 to 11:00am", or " · 9:00am" on a short block) is hidden; it's in the details popover and the block's label. A change tag in the new-plan view keeps only its arrow (or its word, like "New", when it has none), as a block squeezed beside an overlapping one does on desktop; the full text is on hover, in the label and in the changes card.
  - **Other spot** ("Was here", "Moves here"): the same 2px insets and 6px radius as a block, so it's as wide as the card it stands for. Its label is 10px with a 12px line height, centered, and wraps inside the outline.
- **New plan** (Dec 10): while a new plan waits, a bar sits above the tab bar, fixed with it, so the controls never scroll away. `--attention-bg` with a 1px `--attention-border` top edge, 8px 12px padding, 6px gaps. It holds:
  - **A change stepper:** ‹ and › icon buttons (44px, disabled at the ends, no wrapping) around a tile like the changes card's (`--surface`, 1px `--attention-border`, 2px `--attention-strong` while a change is selected): "2 of 3 · Write it up" (12px `--text-muted`) over the change line, "Moves from Sat 10:15am to 1:00pm" (13px / 600), each one line with an ellipsis. With none selected it reads "3 changes" over "Tap to see each one", and a tap selects the first; tapping a selected change lets go of it. With no block moving in this week it's one line, "No blocks move in this week" (13px / 600 `--attention-text`).
  - **The controls:** the plan toggle, Discard (or Back to edit) and Accept, in one row of three (1.3 : 1 : 1).
  - Picking a change scrolls the grid alone to center its block below the day header, never the page (desktop's `scrollIntoView` scrolls the page too, which took the controls off screen). The title row's controls and the changes card's hint and tiles are hidden, since the bar has them; the card keeps its title, other weeks, didn't fit, overlaps and errors. The grid gets shorter so it ends above the bar, and the page gets 220px of bottom padding so the legend scrolls clear of it.
- **Check-in** (Dec 10, after the prototype's phone Check-in screen): the check-in dialog fills the screen (no radius, 100dvh, safe-area padding of 16px on top, 20px at the sides and 24px below), with the same state, checks and request as on desktop; only the layout differs.
  - **Back:** a sideways swipe, either way, closes the screen like the back link. Like the pages, it's native scrolling, so iOS runs it at the screen's full rate: the dialog is a see-through horizontal scroller holding a gap, the screen and a gap, snapping to each and starting on the screen. The swipe scrolls the screen off to that side, showing the page under it (the backdrop is clear on a phone, so that page isn't dimmed), and reaching a gap closes it; let go too soon and it snaps back. The answers' scrolling area passes sideways swipes on to the dialog (`overscroll-behavior: auto contain`). Not while saving or with the catch-up item's dialog open on top.
  - **Top:** a "‹ Week" or "‹ Today" back link (the page it opened from; it closes the screen, like Cancel), then the "Check in" or "Change answer" eyebrow, the session's title (26px / 700) and its when line with the length (14px `--text-muted`).
  - **Answers:** the question ("Did you go?", "Did you do it?") as a 20px / 600 display heading, then one card per answer (`--surface`, 1px `--border`, radius `--radius-card`, 10px apart): a 22px radio circle (2px `--checkbox-border`; picked, a `--text` ring with a dot), the answer (17px / 600) and its hint (14px `--text-muted`, the same words as desktop's hint). The picked card gets a 2px `--text` border. For Partly and No, the picked card holds the rest, in order: How much did you get done? (Partly), the choice for the missed time, and the tile for it, which still opens the catch-up item.
  - **Confirm:** one full-width primary button, 56px tall, 17px: "Confirm", "Confirm and plan catch-up" when Catch up is picked, or "Save anyway" after a fewer-sessions question; "Saving..." while it runs. Under it, the "No answer by ... counts as missed" line, centered.
  - **Not taken from the prototype:** "Pinned. Ended 12 minutes ago.", "fills today's bar", and "Runs this item's on-miss policy" (the choice buttons show the policy as already picked).
- **Project page** (Dec 10, after the prototype's phone Project screen): under the title, the due line (15px `--text-muted`) with the status pill beside it, so the bar card below drops its own title, due line and pill. Edit project is a full-width secondary button under the bar card instead of beside the title. Each subtask is its own card (`--surface`, 1px `--border`, radius `--radius-input`, at least 64px, 8px apart); a done one takes Today's done colors (`--block-done-bg`, `--block-done-border`). Not taken from the prototype: "All remaining work is placed before the deadline." (only the at-risk line exists), the "Other projects" section and "See options".
- **Placed by you** (Dec 10, phone and desktop): a session moved by hand, which the planner won't move, shows the lock icon (14px, `--text-muted`, labelled "Placed by you") on Today's card just before its circle and on a project's subtask just before its hours, as Week's blocks already do. Not on a session already done or missed, or on a fixed event. Unlock is in the Week popover.
- **Notifications banner:** sits under the top safe area (see Notifications).

## Keyboard shortcuts

Draft by Claude, for me to review. Single keys, no combinations to learn. **Touch screens** (`(hover: none) and (pointer: coarse)`, a phone or a tablet without a mouse) have no shortcuts and no "?" button.

| Key | Does | Where |
| --- | --- | --- |
| 1 / 2 / 3 / 4 | Today tab / Week tab / Projects tab / Settings tab | Anywhere |
| N | New item (New project on the Projects page) | Week page, Projects page |
| ← or K / → or J | Previous / next week | Week page |
| T | This week | Week page |
| S | Switch between the current plan and the new plan, like the plan toggle | Week page, while a proposal waits |
| A | Accept the new plan, like Accept | Week page, while the new plan is on screen (not the current plan, where Accept is disabled too) |
| Esc | Back to edit, or Discard when no dialog made the new plan, like that button | Week page, while a proposal waits, with no popover or dialog open (Esc closes those first) |
| E | Edit; for an occurrence, opens the This / All choice | A block under the mouse or with focus, or the item details popover |
| Delete, Backspace or D | Delete; opens the confirm step, never deletes outright | A block under the mouse or with focus, or the item details popover |
| F / R | New frame / New rule | Settings page |
| ? | The list of shortcuts | Anywhere |

- **When they work:** never while typing in a field (text, date, time, select) or while a dialog is open, so typing "n" in a title is just text. A key held with Cmd, Ctrl or Alt is always left to the browser (Cmd+T, Cmd+R). With the item popover open, only E, Delete and ? count, so the week doesn't move out from under it. A block having focus doesn't stop them, since blocks are buttons.
- **Pointing at a block:** E and Delete (or D) work on the block under the mouse without clicking it first, or on the block with keyboard focus when the mouse isn't over one. E on a one-off item opens the edit dialog straight away (its popover shows "Opening..." meanwhile, and any error). E on an occurrence, and Delete on any block, open that block's popover on the "Edit which?" or delete confirm step, so a delete always asks first. With a popover already open, the block under the mouse still wins: E or Delete on another block opens that block's popover in place of the open one. With the mouse on the open popover's own block, or on no block (say, inside the popover), they act on the open popover.
- **Same as clicking:** each shortcut does exactly what its button does, with the same states (E does nothing while Edit is disabled or "Opening..."). In the popover, E and Delete work from any step, so they switch straight between "Edit which?" and the delete confirm; they do nothing while a delete or an edit is loading.
- **The list:** ? or a 44px "?" button at the right of the top bar (secondary-button look, `--text-muted` text, before New item) opens it. It's a native `popover="auto"`, centered with a `--scrim` backdrop, 400px wide (full width minus 32px on narrow screens), `--surface`, 1px `--border`, radius `--radius-card`, 20px padding. It has the title "Keyboard shortcuts" (15px / 600), one row per shortcut (keys on the left in 112px, the action in 14px with where it works under it in 12px `--text-muted`, a 1px `--divider` between rows), and a closing hint: "Shortcuts don't work while you type in a field or a dialog is open." Escape or a click outside closes it.
- **Keys:** each key is a `<kbd>` chip: at least 24px wide, 2px 6px padding, 1px `--border`, radius 6px, `--surface-sunken`, 12px / 600. Two keys for one action read "← or K".
- **Accessibility:** single-key shortcuts can clash with screen readers and voice control (WCAG 2.1.4). This is a one-person app and the keys only act outside text fields, so there is no setting to turn them off for now.

## Time pickers (Dec 10)

Every length and clock time is picked, not typed (`TimePicker.tsx`, helpers in `timeParts.ts`). Native selects, so an iPhone opens each as a scroll wheel and desktop gets a dropdown that also takes the keyboard; no package.

- **Length picker:** two selects side by side with a 6px gap: hours ("0 h" to "99 h", or to "24 h" for Each day, How much did you get done? and a daily limit) and minutes ("0 min" stepping by the slot size: 0, 15, 30, 45 with 15-minute slots). Both start at 0 h 0 min, which means no length: "No limit" for Longest session, and "Pick a length longer than 0 min." where one is required. Each select is 48px tall, 0 10px padding, `--surface`, 1px `--border`, radius `--radius-input`, 16px text (under 16px, iOS zooms in on focus); `--attention-strong` border when invalid.
- **Clock picker:** three selects: the hour (1 to 12), the minutes ("00", "15", "30", "45" with 15-minute slots) and AM or PM, each with 0 8px padding, otherwise like the length picker. Used for an Exact time or Time range's start and end, Only between, a due time (items and projects), a frame's hours and a time preference's ranges. A time not set yet shows "--" in the hour; an optional one (Only between) keeps "--" there, and picking it clears the time. In a start and end pair, "to" sits between the two pickers; on a phone they stack, start over "to" over end, and a due date stacks over its time.
- **Step:** the planner's slot size, never a hardcoded 15. Before the week has loaded (a rule or project dialog opened first), the minutes step by 5.
- **Values off the grid:** a value saved before the pickers, like a 50m estimate or a 9:10 class, shows as an extra choice ("50 min", "10") in its place among the others, so opening and saving never changes it by itself. The default due time, 11:59pm, is one too: its minutes wheel shows 59 as an extra choice. Other new values can only be on the grid.
- The form keeps the same text as before ("1h 30m" or empty for a length, "14:30" or empty for a time), so parsing, checks and saving are unchanged.

## Controls

- **Primary button:** `--accent` background, `--accent-contrast` text, no border, radius `--radius-control`, min-height `--tap`, 0 18px padding, 15px / 600.
- **Secondary button:** `--surface` background, 1px `--border`, `--text`, otherwise the same as primary.
- **Icon button** (week arrows, the gear, the new-plan bar's stepper): 44 x 44px, `--surface`, 1px `--border`, radius `--radius-control`, `color: var(--text)` (the gear: `--text-muted`), with an 18px chevron icon (stroke `--text`, stroke-width 2, round caps and joins) or a 24px phone icon. Every button holding a `currentColor` icon sets its color, the project dialog's 32px row buttons included: left unset, iOS Safari draws the icon in its system blue.
- **Segmented choice** (toggles like "Current plan / Option 2", weekday pickers): selected is `--accent` background with white text. Unselected is `--surface` with a 1px `--border`. Radius `--radius-control`, height 44px, 13 to 14px / 600.
- **Text input** (Milestone 3): 48px tall, `--surface`, 1px `--border`, radius `--radius-input`, 0 14px padding, 16px text. Its label sits above it with a 6px gap, at 13px / 600.
- **Dropdown list option:** at least 44px tall, 15px text, 1px `--divider` between options. The selected option has an `--accent-tint` background, 600 weight and an `--accent` check on the right.
- **Switch:** a 48 x 28px track (`--accent` when on) with a 22px white knob, inside a 44px tall hit area.
- **Checkbox circle** (marking a block done, Today view): a 24px circle with a 2px `--checkbox-border` in a 44px hit area. When done, it's a filled 26px `--accent` circle with a white check.
- **Progress bar** (Today view): 8px tall `--border` track, `--accent` fill, radius 4px. A project's bar (Dec 12) fills with one gradient laid across the whole track, `--attention-strong` at the left to `--accent` at the right, so the fill's leading edge is orange near the start and green when nearly done.
- **Focus:** the 2px `--accent` outline from `tokens.css`. Never remove it.

## Don'ts

- No raw hex values in components. Add a token to `tokens.css` if one is missing, and note it here.
- No shadows. Depth comes from borders and the off-white page.
- No new fonts, icon packs or UI libraries without asking.
- Don't change the layout of screens that the PRD says will be rebuilt (Today, dragging). This spec only sets their look. The check-in dialog is no longer on that list (Nov 18, 2026).
