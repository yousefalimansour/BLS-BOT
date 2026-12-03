# BLS Spain–Mauritania slot monitor: project documentation

> **Status (2026-12-03):** the code is complete and tested (82 automated
> tests, plus end-to-end runs against a local fake portal covering every
> poll outcome). Two real values are confirmed from a 2026-12-02 live
> screenshot and already wired in: the check page (`/manage-appointments`)
> and the no-slot text. It has **not** run against the live BLS portal with
> real credentials yet. The next step is the rest of recon — the login path,
> the real slot DOM, and whether a captcha appears on the slot-selection
> page (see [RECON-CHECKLIST.md](../RECON-CHECKLIST.md)).

This document explains the problem from the client meeting
(`Mostaql_Meeting_Notes.pdf`), what this project does about it, how it
works, and what it deliberately does not do. Related files:
[README.md](../README.md) (quick start),
[RECON-CHECKLIST.md](../RECON-CHECKLIST.md) (what to collect from the live
site), [CLAUDE_PROMPT.md](../CLAUDE_PROMPT.md) (the task list to finish
setup) and [REPOS.md](REPOS.md) (what other public BLS projects teach us).

## Contents

1. [The problem](#1-the-problem)
2. [What the client asked for](#2-what-the-client-asked-for)
3. [Our solution on one page](#3-our-solution-on-one-page)
4. [Requirement by requirement](#4-requirement-by-requirement)
5. [How it works](#5-how-it-works)
6. [How a slot drop plays out](#6-how-a-slot-drop-plays-out)
7. [Day-to-day operation](#7-day-to-day-operation)
8. [What we deliberately do not build, and why](#8-what-we-deliberately-do-not-build-and-why)
9. [Decisions and open questions for the client](#9-decisions-and-open-questions-for-the-client)
10. [Risks](#10-risks)
11. [Status and roadmap](#11-status-and-roadmap)
12. [Reference](#12-reference)

---

## 1. The problem

The client (Mohamed) runs a travel agency in Mauritania and books visa
appointments for customers. Every embassy works normally except Spain.
Spanish visa appointments go through one intermediary, BLS International,
via its portal <https://spain-mauritania.blsinternational.com/>. The client
only needs the **Nouakchott** centre (BLS also has an office in Nouadhibou,
which is out of scope).

What makes it hard, according to the meeting:

| Fact from the meeting | Why it matters |
|---|---|
| About **30–40 appointments a day** are released. | Supply is tiny compared with demand. |
| Each day the portal opens **the next day's** appointments, at **no fixed time**. | Someone has to watch 24 hours a day. |
| Remote operators (the notes mention Morocco and Algeria) collect applicants' details and book with **scripts running 24/7**. | Manual booking is effectively impossible; there is real competition. |
| When slots drop, the portal slows down. Even **login keeps saying "please wait"** and needs several tries. | Logging in at drop time loses the race before it starts. |
| The client calls **login the hardest step**: "if we get past it, the rest is easier". | Login is the bottleneck to design around. |
| The portal **blocks bots** (the client says it uses "AI" detection). A **captcha and per-minute request limits** are likely, to be confirmed. | Aggressive automation gets accounts and IPs banned. |
| The portal had a **recent update**. | Anything known about older versions may be out of date. |

## 2. What the client asked for

We first understood the request as a notification system. The meeting
clarified that the client wants **the booking itself**, done automatically.

The requirements, numbered so section 4 can refer to them:

| ID | Requirement (from the notes) |
|---|---|
| R1 | Book the appointment automatically the moment it drops, not just notify. |
| R2 | Booking only: no customer data to fill in. The client prepares accounts beforehand and completes the data after booking. |
| R3 | Run 24 hours a day, since there is no fixed release time. |
| R4 | Nouakchott only. |
| R5 | Each admin has their own account and session, so accounts don't conflict (the client reports the site blocks when more than one person uses the same login). |
| R6 | 5 admins (Mohamed's staff), up to 10. |
| R7 | One account books exactly one appointment; every applicant needs their own account. |
| R8 | Get past login, the hardest step. |
| R9 | Cope with the site slowing down at drop time. |
| R10 | Don't get blocked ("the bot must be strong"). |
| R11 | Deal with a likely captcha and request limits. |
| R12 | Up to 15 bookings at the same time; 15 of the 30–40 daily slots would be excellent. |
| R13 | Form doesn't matter (Python desktop app or website), as long as it books. |
| R14 | As soon as possible; no fixed deadline. |
| R15 | Web automation that imitates a user, since an agreement with BLS is impossible. |

The booking flow as the client described it:

1. The client creates each account on the BLS site by hand (uploading the
   passport photo fills in the applicant's data).
2. Usernames and passwords go into the tool.
3. The tool logs in to each account in its own session.
4. It keeps refreshing until appointments appear.
5. When they do, a calendar appears. Days with slots are **green**. Clicking
   a day shows times (e.g. `8:50 AM`) of type **Premium** or **Normal**. Each
   time is a *slot*.
6. Clicking a slot books it: **one click**, no data to fill in.
7. The appointment now belongs to that account; the client logs in later to
   complete the applicant's details.

Path on the site, still to be confirmed with screenshots: **login → Book →
Manage** (last page before the appointments) **→ appointments page**, which
only appears when slots are available.

## 3. Our solution on one page

**The idea:** split the problem into the parts a tool can do reliably and
politely, and the one part that stays with a person.

**What the tool does**

1. **Keeps every account logged in, all the time ("warm sessions").** Each
   account is logged in once, by hand, with a helper script. The tool saves
   that session and reuses it, and only logs in again if the session dies.
   So at drop time, when login is slowest, nobody has to log in.
2. **Watches every account's appointments page 24/7**, at random intervals
   of 45–90 seconds.
3. **Sends a Telegram alert the moment new slots appear:** which account,
   which dates, which times (Normal/Premium), and the link to open.
4. **Fails loudly.** Bot challenges, expired sessions, errors and crashed
   tasks all send a Telegram message, plus a "still alive" heartbeat every 6
   hours, so silence never means "maybe it's broken".

**What a person does:** opens the portal and clicks the slot. Per the notes
that is one click with no data to type.

**What the tool does not do, by design:** click the slot by itself, solve
captchas, or disguise itself as a human browser. See
[section 8](#8-what-we-deliberately-do-not-build-and-why).

**Why this split:**

- It goes after the pain the client named first: getting past login and
  being ready at an unpredictable time.
- It keeps the load on the portal low, and with it the risk of banned
  accounts. Those accounts hold real applicants' passport data.
- It leaves the riskiest choice, automating the grab, to an open decision
  with the client instead of hiding it in the code.

**The honest bottom line:** this tool makes sure the team always knows about
a drop within seconds to a minute, and the accounts are always logged in. It
does **not** guarantee beating the remote scripts to a slot. Whether a
person clicking is fast enough depends on how long slots stay available, and
nobody knows that yet. The first live week can measure it (see
[section 6](#6-how-a-slot-drop-plays-out)).

## 4. Requirement by requirement

| ID | How the project handles it | Status |
|---|---|---|
| R1 Auto-book | Not done. The tool alerts and a person books. `bls_bot/booker.py` is an intentional stub. | **Out of scope: client decision needed** ([§9](#9-decisions-and-open-questions-for-the-client)) |
| R2 Booking only, no data | Nothing to build: the tool never fills in or reads applicant data. | Done |
| R3 24/7 | Runs as a Linux systemd service with automatic restart, self-healing sessions and a heartbeat. | Done (deploy pending) |
| R4 Nouakchott only | Set by which page and which slot elements the tool watches. `check_url` is confirmed (`/manage-appointments`, from a 2026-12-02 live screenshot); `slot_selector` still needs the real DOM. | **Partly done; slot_selector needs recon** |
| R5 Separate session per account | One isolated browser context and one saved session file per account. Accounts never share cookies. | Done |
| R6 5–10 admins | Any number of accounts in `config.yaml`. Load on the site grows with the count ([§6](#6-how-a-slot-drop-plays-out)). | Done |
| R7 One booking per account | Alerts name the account, so the person books once with it. Remove an account from the config after it has booked. | Done (manual step) |
| R8 Get past login | Warm sessions: log in once by hand (`bootstrap_session.py`), reuse the session, refresh it every 15 min, re-login only when it expires. A 2026-12-02 screenshot showed a plain Email+Password form with no visible captcha. Login detection scans past hidden decoy fields (some BLS portals ship several) instead of trusting the first match. | Done; **auto re-login needs recon to confirm no hidden captcha** (see R11) |
| R9 Slow site at drop time | Nobody logs in at drop time. Generous timeouts (30 s per page). Failures back off instead of hammering. | Done |
| R10 Don't get blocked | Polite random pacing and no re-login per poll. No disguise layer: if the site flags the tool, it backs off and alerts instead of forcing another login attempt while blocked. | **Partly, by design** ([§8](#8-what-we-deliberately-do-not-build-and-why)) |
| R11 Captcha / rate limits | Captchas are never solved by the tool. A person solves the login captcha during the one-time manual login. A rate-limit or block response is detected and alerted (urgent chat) with no further login attempts while it lasts. Polling stays at 30 s or slower. | **Captcha-on-login unconfirmed by recon**; solving is out of scope |
| R12 15 of 30–40 slots | Not guaranteed. Depends on how fast a person can click after the alert. | **Unknown: measure in week 1** |
| R13 Any form | A background service on a VPS, with Telegram as the user interface. Every admin gets alerts on their phone. | Done |
| R14 ASAP | Code done; blocked on a test account for recon. | In progress |
| R15 Imitate a user | Drives the real site in a real Chromium browser (Playwright), the same pages a person sees. | Done |

## 5. How it works

### 5.1 Architecture

```
                              config.yaml
                    (site URLs, selectors, accounts,
                     Telegram, timing settings)
                                   │
                                   ▼
┌──────────────────────────── orchestrator ────────────────────────────┐
│ one Chromium process · heartbeat task · clean shutdown on SIGTERM    │
│ alerts if any account task dies unexpectedly                         │
│                                                                      │
│  ┌─── poller: admin1 ───┐  ┌─── poller: admin2 ───┐                  │
│  │ own browser context  │  │ own browser context  │   ... one per    │
│  │ SiteSession          │  │ SiteSession          │       account    │
│  │  · warm login        │  │  · warm login        │                  │
│  │  · read slots        │  │  · read slots        │                  │
│  │ SeenSlots (memory)   │  │ SeenSlots (memory)   │                  │
│  └──────────┬───────────┘  └──────────┬───────────┘                  │
└─────────────┼─────────────────────────┼──────────────────────────────┘
              ▼                         ▼
   spain-mauritania.blsinternational.com          Telegram ──► admins' phones
                                                  (alerts, heartbeat)
```

Each account is fully isolated: if one account is logged out, challenged or
crashes, the others carry on.

### 5.2 One account's loop

```
 start
   │
   ▼
 open browser context  ◄──────── loads state/<account>/storage_state.json
   │
   ▼
 ensure_logged_in ── session still valid? ── yes ──┐
   │ no: fill the login form with the stored password│
   ▼                                                 │
 save the session ◄──────────────────────────────────┘
   │
   ▼
 ┌─► fetch_availability (open the appointments page)
 │     │
 │     ├─ slots found ──► new since last alert? ── yes ──► Telegram "NEW SLOTS"
 │     ├─ page loaded, no slots ──► stay quiet
 │     ├─ login form shown ──► session expired ─┐
 │     ├─ challenge page ──► backing off        ├─► alert, wait, and if needed
 │     └─ error / timeout ─────────────────────┘    rebuild context + log in again
 │
 └── random sleep 45–90 s
```

### 5.3 Warm sessions (the answer to "login is the hardest step")

- **One-time manual login.** `scripts/bootstrap_session.py` opens a visible
  browser window for each account. A person logs in by hand and handles any
  captcha or verification code there; the script never touches them. It
  then checks that the session works and saves it to
  `state/<account>/storage_state.json` (the cookies).
- **Reuse.** The monitor starts each account's browser context from that
  file, so it is already logged in.
- **Validity check.** `ensure_logged_in` opens the login page. If no login
  form appears, the session is valid and nothing is typed. If the form
  appears, it logs in with the stored password. That automatic re-login
  only works if the login form has **no captcha**, which recon must
  confirm (see [§9](#9-decisions-and-open-questions-for-the-client), Q5).
- **Refresh.** The session file is re-saved after every login and every 15
  minutes while polling, so a restart picks up fresh cookies instead of
  forcing a new login.
- **Never re-login per poll.** Login attempts are the scarcest and most
  watched resource, so polls only ever reuse the existing session.

### 5.4 Reading the calendar

The notes describe green days and time slots (`8:50 AM`, Premium/Normal).
The tool reads them with settings in `site:`:

| Setting | Meaning | Value |
|---|---|---|
| `site.check_url` | The page to watch. | **Confirmed** `…/manage-appointments`, from a live 2026-12-02 screenshot: logged in → Manage → an existing appointment's "More actions" → "Continue to slot selection" lands exactly here. |
| `site.slot_selector` | A CSS selector matching **available** slots only, never greyed-out ones. | Still a recon TODO — the screenshot shows pill-shaped time buttons under "Normal"/"Premium" headers, but the real class names need the DOM. |
| `site.date_attribute` | The attribute on a slot element that holds its date. | TODO, depends on the above. |
| `site.logged_in_selector` | Optional: a selector present **only** when logged in (e.g. a nav link). When set, it overrides the weaker "no login form visible" check. | Optional; not yet set. |

Each poll ends in exactly one classified outcome (`bls_bot/bls_site.py`'s
`PollProblem` hierarchy — see [§5.6](#56-when-things-go-wrong)):

| What the page shows | Result |
|---|---|
| Slot elements | `{date: [labels]}`, e.g. `{"2026-12-05": ["08:50 AM Premium"]}` |
| The confirmed no-slot text ("No slots available right now") or an older BLS-style equivalent | `{}`, no alert |
| An unrecognised empty page (no slots, no known no-slot text) | `{}`, but logged as a warning with an HTML+screenshot snapshot saved to `state/<account>/snapshots/` — a stale selector is never silently mistaken for "no slots" |
| The login form (or `logged_in_selector` absent) | `SessionExpired`: alert, then log in again. A dead session is **never** reported as "no slots". |
| A CAPTCHA / number-grid ("Please select all boxes") | `ChallengeDetected`: alert, a human is needed |
| A hard block (Cloudflare "Unusual activity detected", 403) | `SiteBlocked`: urgent alert, back off, **never** forces another login attempt while blocked |
| A rate limit ("Too Many Requests", 429) | `RateLimited`: urgent alert, same no-relogin policy |
| A transient overload (5xx, "Temporarily Unavailable" — common exactly at drop time) | `SiteOverloaded`: short quiet retry, no alert, doesn't count as a failure |

The page-text signatures for each category (seeded from `docs/REPOS.md`'s
survey of other BLS portals, plus the confirmed real no-slot text) can be
extended or overridden per category in `config.yaml`'s `signatures:` section
without touching code once recon confirms the real wording.

Still to do after recon (task 3 in CLAUDE_PROMPT.md): confirm the real
`slot_selector`/`date_attribute`, and whether the number-grid captcha
appears often enough on the slot-selection page to require the human
hand-off mode ([§7](#7-day-to-day-operation)) rather than unattended polling.

### 5.5 No duplicate alerts

`SeenSlots` remembers every `(date, slot)` pair it has already alerted
about, saved per account in `state/<account>/seen_slots.json`. The same
slots seen on the next poll, or after a restart, don't trigger a second
alert. One known limit is listed in [§11](#11-status-and-roadmap): a slot
that disappears and comes back is not re-alerted, and each account still
alerts separately (not yet merged across accounts for the same drop).

### 5.6 When things go wrong

Every outcome but a transient overload goes to Telegram; which chat depends
on urgency (see [§5.8](#58-two-telegram-chats)).

| Event | What the tool does | Chat |
|---|---|---|
| New slots found | Names, dates, times, and a link. | Urgent |
| CAPTCHA / number-grid shown | Waits (backoff), doubling each time from 120 s up to 30 min. After 3 in a row, it starts a fresh context and logs in again. | Status |
| Session expired (login form on the check page) | Backs off, rebuilds the context, logs in again with the stored password. | Status |
| **Blocked** (Cloudflare "unusual activity", 403) | Backs off, **never** forces a fresh login while blocked (that would spend the scarcest resource against an active block). | **Urgent** |
| **Rate-limited** ("Too Many Requests", 429) | Same policy as blocked. | **Urgent** |
| Site overloaded (5xx, "Temporarily Unavailable") — common exactly at drop time | A short fixed retry (default 30 s), **no alert**, doesn't grow the backoff or count toward anything — missing a drop because the site briefly hiccuped would defeat the point. | none |
| Login rejected (form still there after submitting) | Backs off and retries later. | Status |
| Network error, timeout, page crash | Backs off and rebuilds the context. | Status |
| An unrecognised empty page (selector likely stale) | Logged as a warning; an HTML + screenshot snapshot is saved to `state/<account>/snapshots/` for a quick diff against what changed. | none (visible in logs/snapshots, not paged) |
| A bug kills one account's task | Alerts immediately; the other accounts keep running. The heartbeat lists the stopped account. | Urgent |
| Telegram rejects a message (wrong token or chat id) | Logs an ERROR (visible in `journalctl`), with the bot token hidden. | none (Telegram itself is the problem) |
| The whole process crashes | systemd restarts it after 30 s. | — |

Backoff resets to 120 s after the next successful poll. Blocked/rate-limited
situations never force a fresh login, so a long block costs repeated alerts
but not repeated login attempts. During a long outage of any other kind,
each account sends at most about two alerts an hour.

### 5.7 Pacing and load

| Setting | Default | Notes |
|---|---|---|
| Poll interval | random 45–90 s per account | Never below 30 s without an explicit decision (ban risk). |
| Pause after an alert | 1–3 s | No rapid follow-up requests. |
| Page load timeout | 30 s | The site is slow at drop time. |
| Wait for slot elements | 10 s | Then the page counts as empty (checked after the faster HTTP-status-based checks for blocked/rate-limited/overloaded, which don't wait). |
| Backoff | 120 s → 30 min | Doubles per consecutive failure (not for overloaded - see below). |
| Overloaded retry | 30 s, fixed | No growth, no alert - this is the common "site is slow exactly when slots drop" case. |
| Session file refresh | at most every 15 min | |
| Heartbeat | every 6 h | Set `heartbeat_hours: 0` to turn it off. |

Load on the portal: each account loads one page roughly every 67 seconds,
so **5 accounts ≈ 4–5 page loads a minute, 15 accounts ≈ 13 a minute**,
all from one IP address. That is modest per account, but it adds up. It is
the reason not to shorten the interval casually.

### 5.8 Two Telegram chats

`telegram.chat_id` is the urgent chat: NEW SLOTS, blocked, rate-limited, and
"a task stopped unexpectedly". An optional `telegram.status_chat_id` takes
everything else (session warm, retry/backoff notices, startup, heartbeat),
so the chat that matters never gets buried under routine noise. Leave
`status_chat_id` unset and both kinds go to the one `chat_id`, identical to
the tool's original single-chat behaviour.

### 5.9 Measuring slot lifetime

`state/<account>/slot_history.jsonl` logs one line each time a previously
seen `(date, slot)` is no longer present, with `first_seen`, `last_seen` and
`lifetime_seconds`. It changes no alerting behaviour - it exists purely to
answer the question in [§6](#6-how-a-slot-drop-plays-out): does a slot
realistically stay available long enough for a person to book it? The
figure is an approximation (the slot could have vanished any time between
the previous poll and the one that noticed), good enough to tell "minutes"
from "seconds" after a few real drops.

### 5.10 What is stored on disk

```
state/
  admin1/
    storage_state.json       # session cookies: treat like a password
    seen_slots.json          # slots already alerted
    slot_history.jsonl       # how long each slot stayed bookable (§5.9)
    snapshots/                # HTML + screenshot when a page isn't recognised
  admin2/ …
  traffic-log-*.json         # only from the recon script
config.yaml                  # passwords + Telegram token: never commit, never share
```

Both `config.yaml` and `state/` are in `.gitignore`.

## 6. How a slot drop plays out

```
t = 0        BLS publishes tomorrow's slots
t ≈ 0–90 s   the next poll by an account sees them
             (average ≈ 35 s with 1 account; see the table below)
+ 2–5 s      page load + parsing
+ ~1 s       Telegram alert reaches the phones
+ ?          a person opens the portal and clicks the slot   ◄── the unknown
```

**How fast the tool notices a drop.** The figures assume every account sees
the same calendar, which recon must confirm (Q3). Accounts poll
independently, so more accounts notice a drop sooner:

| Accounts polling | Average delay before a poll sees a new slot |
|---|---|
| 1 | ≈ 35 s (worst case ≈ 90 s) |
| 5 | ≈ 11 s |
| 15 | ≈ 4 s |

**The honest race math.** The scripts we compete with reportedly poll every
few seconds and click automatically. The tool notices fast enough. The open
question is the last step: how long a person needs to get to the slot, and
whether the slot is still there. That depends on one number nobody has
measured yet: **how long slots stay available after a drop.**

- If slots last **minutes**, a person reacting to the alert can book, and
  the client's target of up to 15 of the 30–40 daily slots is realistic.
- If slots vanish within **seconds**, no polite tool with a person in the
  loop will win them. That is a fact to bring to the client conversation
  (§9), not a gap to fill quietly.

**This is now measured, not just recommended.** `state/<account>/
slot_history.jsonl` ([§5.9](#59-measuring-slot-lifetime)) logs exactly this
from the first live run. A week of real drops turns this debate into a
number.

## 7. Day-to-day operation

### One-time setup

1. **Accounts:** the client creates the BLS accounts as they do today (one
   per applicant, passport upload).
2. **Create the appointment application.** Per the live portal (confirmed
   2026-12-02): log in, **Book → fill the form**, and the appointment lands
   "In progress / TBD - Pick a slot" under **Manage**. The calendar at
   `check_url` only shows up via that appointment's "More actions →
   Continue to slot selection" - the bot needs this step done first for
   each account, same as the manual process today.
3. **Config:** add each account to `config.yaml`. Name accounts with codes,
   e.g. `adm2-c04`, not applicants' names: account names appear in Telegram
   messages.
4. **Login once per account:** `python scripts/bootstrap_session.py
   --account <name>` on a machine with a screen. Log in by hand in the
   window, then press Enter in the terminal.
5. **Telegram:** create a bot with @BotFather and put the admins in one
   Telegram group for `chat_id` (urgent alerts). Optionally a second,
   quieter group for `status_chat_id` (startup/heartbeat/retry noise) -
   see [§5.8](#58-two-telegram-chats). Every alert names the account, so
   each admin knows when it is theirs.
6. **VPS:** run `bash ops/vps-setup.sh`, copy `config.yaml` and `state/` over,
   install the systemd service (see §12).

### Every day

| Situation | Action |
|---|---|
| `NEW SLOTS` alert | The admin who owns that account opens the portal and books immediately. |
| An account has booked | Remove it from `config.yaml` and restart the service, so it stops polling. |
| New applicant | Create the BLS account and its appointment application (step 2 above), add it to the config, run bootstrap for it, restart. |
| "session expired" alerts that keep coming | Auto re-login is failing (probably a captcha, or the application slot got reset). Run bootstrap for that account by hand. |
| Repeated "CAPTCHA / verification step" alerts | Check the site by hand from a browser. Don't shorten intervals. Consider pausing that account (or switching it to the human hand-off mode below if this is frequent). |
| **"blocked by the site" or "rate-limited" alerts (urgent chat)** | The tool is already backing off and will not attempt another login. Stop polling that account by hand if it repeats; check the IP/account isn't flagged more broadly. |
| No heartbeat for over 6 h | Check the VPS: `systemctl status bls-bot`, `journalctl -u bls-bot -n 200`. |

### The weak link: getting a person into the account fast

The warm session lives in the tool's own (invisible) browser on the VPS,
not in the admin's browser. When an alert arrives, the admin still has to
reach the slot **logged in to that account**. That has two problems:

- Logging in on their own device at drop time is exactly the slow step the
  notes warn about.
- The client reports that the site blocks when more than one person uses
  the same login. A second session on the same account (the admin's, next
  to the tool's) may get one of them kicked out or flagged. The tool would
  then see "session expired" and log in again, possibly kicking out the
  admin mid-booking (it waits at least 120 s first).

There are two ways forward. Pick one after recon answers Q2:

- **(a) Admin logs in on alert.** Nothing to build. Slow at drop time, and
  works only if the site tolerates two sessions per account.
- **(b) Hand-off in the tool's own window.** Each admin runs the monitor on
  their own PC with a visible window, for their own accounts. On an alert,
  the calendar is already open and logged in; the admin clicks the slot
  there. One session per account, no login at drop time, and the booking
  click stays human. Not built yet: the monitor would keep the calendar
  tab open instead of closing it after each poll. This is also the
  "desktop app" form mentioned in the notes.

## 8. What we deliberately do not build, and why

Three things in the meeting notes are intentionally **not** part of this
project. The gaps are marked in the code itself (`booker.py`, `captcha.py`)
and in the README's "Scope line".

| Not built | Asked for in the notes | Why not |
|---|---|---|
| **Automatic booking click** | R1: "book automatically the moment it drops" | Automating the grab is what the portal's defences target most. Getting caught can burn accounts that carry real applicants' passport data. Whether to accept that risk is the client's decision, made openly and priced in, not something to slip into the code. |
| **Captcha / challenge solving** | R11 | Defeating a site's challenges without permission is outside this project's scope. A challenge means the tool alerts a person and backs off. |
| **Anti-detection ("make the bot strong")** | R10 | Disguising the browser, rotating proxies or faking fingerprints is an arms race with the portal. When the portal flags the tool, the correct behaviour is to stop and tell a person, not to fight. |

What this means in practice: at polite polling rates the tool reliably
**sees** drops and tells the team at once. It does not try to **be first**
by out-botting rival scripts. If the client's requirement is strictly "be
first, every time", that is a scope and risk conversation (§9).

## 9. Decisions and open questions for the client

### Decision needed: how the booking happens

| Option | What it means | Status |
|---|---|---|
| **A. Alert only** | The tool alerts; an admin logs in and books. | Built |
| **B. Alert + hand-off** | The tool keeps each account's calendar open and logged in on the admin's PC; on an alert, the admin clicks the slot there. | Feasible; not built (§7) |
| **C. Automatic booking click** | The tool clicks the slot itself. | Outside this project's scope. It needs an explicit, documented client decision accepting the account-ban risk, and would be quoted separately. |

### Questions to answer (most of them during recon)

| # | Question | Why it matters |
|---|---|---|
| Q1 | How many accounts run at once: 5 (one per admin) or one per applicant (up to 15)? The notes say both "5 accounts" and "each applicant needs their own account". | Load on the site, detection speed, alert volume. |
| Q2 | Can one BLS account have two sessions at once (tool + admin)? | Decides option A vs B (§7). |
| Q3 | Does every account see the same calendar, or does it depend on visa category or account? | Detection-speed estimate; whether one alert serves everyone. |
| Q4 | Normal, Premium, or both? **Partly answered:** a 2026-12-02 screenshot shows both displayed together on the slot page, not a per-account choice. | Could filter alerts to the wanted type ([§11](#11-status-and-roadmap) P2). |
| Q5 | Is there a captcha on the login form? **Partly answered:** that same screenshot shows a plain Email+Password login with none visible - but a captcha can appear only after failed attempts or under load, so this isn't final. | If yes even sometimes, automatic re-login can fail unpredictably; sessions may need renewing by hand. |
| Q6 | Is there a captcha or extra check on the slot-selection page, or at the booking click itself? **This is the deciding question for §7's option A/B vs. needing human hand-off ([§7](#7-day-to-day-operation)):** if it appears often, unattended polling can't work and each admin should run the monitor with a visible window instead. | Affects polling and the human booking step. |
| Q7 | Does the client accept, in writing, that BLS accounts and IPs may be banned? | Automating the portal is against BLS's terms of service. |

## 10. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| BLS bans accounts or IP | Medium | Applicants' accounts lost, must be recreated | Polite pacing, no re-login per poll, back off on challenges, no auto-click |
| Login has a captcha, so auto re-login fails | Likely (to confirm) | Sessions need manual renewal | Manual bootstrap; alerts tell you when |
| Slots vanish faster than a person can click | Unknown | Target R12 missed | Measure slot lifetime in week 1; decide with data |
| Portal update changes the page | Medium | Missed slots | Fixture tests; "no-slot signature" check (task 3); heartbeat |
| VPS (datacenter) IP gets challenged more than a home connection | Medium | Constant backoff | Test from the VPS early; it fails loud rather than silent |
| Credentials leak | Low | Access to applicants' accounts | `config.yaml` with `chmod 600`, dedicated VPS user, never commit or paste it |
| Legal attention | Low–medium | Appointment-grabbing bots have drawn legal action in several countries | Client informed; alert-only scope |

## 11. Status and roadmap

### Done

- Full monitor: multi-account orchestrator, warm sessions, polling, diffed
  alerts, backoff, heartbeat, supervision of account tasks.
- **Outcome taxonomy** (`bls_bot/bls_site.py`): every poll is classified as
  slots / no-slots / session-expired / needs-human / blocked / rate-limited
  / overloaded, each with its own alert routing and backoff policy
  ([§5.4](#54-reading-the-calendar), [§5.6](#56-when-things-go-wrong)).
- **Decoy-proof login detection** (P0-1): scans for the first genuinely
  visible email/password field instead of trusting `.first`, which BLS
  "Global" login pages with hidden duplicate fields can fool. Also used by
  `bootstrap_session.py`.
- **Positive logged-in marker** (P0-4): optional `site.logged_in_selector`.
- **Confirmed real values** from a 2026-12-02 live screenshot: `check_url`
  (`/manage-appointments`) and the real no-slot text ("No slots available
  right now") are wired in as defaults.
- **Diagnostic snapshots** (P1-1): an unrecognised empty page saves HTML +
  screenshot instead of silently returning "no slots".
- **Slot-lifetime log** (P1-4): `state/<account>/slot_history.jsonl`
  ([§5.9](#59-measuring-slot-lifetime)).
- **Two-chat Telegram routing** (P1-5): urgent vs. status, `status_chat_id`.
- Recon tools: `bootstrap_session.py` (manual login) and
  `capture_traffic.py` (records the portal's background requests; finish by
  closing the browser window).
- 82 automated tests, including real-browser tests against a local fake
  portal (never the live site) covering every outcome category. End-to-end
  runs verified locally, including the full taxonomy against real Chromium.
- VPS setup script and systemd unit.

### Next (needs a test account), from CLAUDE_PROMPT.md

1. Recon: confirm login path, get the real slot-selection DOM (`slot_selector`
   / `date_attribute`), confirm whether a captcha/number-grid appears on
   that page (decides §7 option A/B vs. human hand-off), background
   slot-data request (if any).
2. Fill in `config.yaml`; `check-config` passes with no `!` lines.
3. Verify the login round-trip with `bootstrap_session.py`.
4. A 30-minute supervised run with no false alerts.
5. If recon finds a slot-data request returning JSON, poll that instead of
   rendering the whole page (lighter and faster).
6. Telegram end to end, including the heartbeat and the two-chat split.
7. Deploy to the VPS; 24 h clean run.

### Proposed improvements (all monitoring-only)

| Improvement | Why | Status |
|---|---|---|
| Alert on **reappearance** (compare with the previous poll instead of "ever seen") | A cancelled slot that comes back currently isn't re-alerted. If a slot has no date attribute, the fallback key is its label, so "08:50 AM" alerted once is ignored on every later day. | Not done |
| **One alert per drop** across accounts | With N accounts the same drop produces N identical messages. | Not done |
| **Human hand-off mode** (visible, persistent per-admin window; see §7 option B) | Needed if Q6 shows the number-grid appears often on the slot page. | Not done; depends on recon |
| Telegram `/status`, `/pause`, `/resume` commands | Lets admins see/control accounts from their phones. | Not done |
| Optional **Normal/Premium filter** | If the client only wants one type (Q4). | Not done |

## 12. Reference

### Commands

```bash
python -m bls_bot check-config        # validate; lists every remaining TODO (exit 0 = complete)
python -m bls_bot accounts            # accounts and whether each has a saved session
python -m bls_bot run                 # the 24/7 monitor (Ctrl+C / SIGTERM stops it)

python scripts/bootstrap_session.py [--account NAME]   # one-time manual login, saves the session
python scripts/capture_traffic.py                      # recon: record background requests

python -m pytest tests/ -q            # tests (browser tests skip if Chromium isn't installed)
```

On Windows, use `.venv\Scripts\python` in place of `python`.

### VPS deployment

```bash
bash ops/vps-setup.sh                 # venv, dependencies, Chromium
# fresh Ubuntu may also need: sudo apt install python3-venv
#                              sudo .venv/bin/playwright install-deps chromium
# edit User= and WorkingDirectory= in ops/systemd/bls-bot.service, then:
sudo cp ops/systemd/bls-bot.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now bls-bot
journalctl -u bls-bot -f              # live logs
```

### Configuration (`config.yaml`)

| Key | Meaning | Default |
|---|---|---|
| `site.base_url` | Portal root | `https://spain-mauritania.blsinternational.com` |
| `site.login_path` | Login page path | recon |
| `site.check_url` | Page to watch for slots | **confirmed**: `…/manage-appointments` |
| `site.slot_selector` | CSS selector for available slots | recon |
| `site.date_attribute` | Slot attribute holding the date | `data-date` |
| `site.logged_in_selector` | Optional positive "session valid" marker (e.g. a Logout link) | unset → falls back to "no login form visible" |
| `accounts[].name/email/password` | One entry per BLS account; names must be unique | — |
| `telegram.bot_token`, `telegram.chat_id` | Urgent chat: NEW SLOTS, blocked, rate-limited, task-stopped | — (without them alerts only go to the log) |
| `telegram.status_chat_id` | Optional quieter chat for routine messages | unset → falls back to `chat_id` |
| `signatures.<category>` | Override/extend the built-in page-text signatures (`blocked`, `rate_limited`, `overloaded`, `needs_human`, `no_slots`) | sensible built-ins, see `config.example.yaml` |
| `settings.min_interval_seconds` / `max_interval_seconds` | Random poll interval | 45 / 90 |
| `settings.backoff_initial_seconds` / `backoff_max_seconds` | Failure backoff | 120 / 1800 |
| `settings.overloaded_retry_seconds` | Fixed quiet retry after a transient site overload | 30 |
| `settings.max_consecutive_challenges` | Challenges before a fresh login | 3 |
| `settings.heartbeat_hours` | Heartbeat period (0 = off) | 6 |
| `settings.headless` | Hide the browser window (set `false` for the first local run) | `true` |
| `settings.log_level` | Log detail | `INFO` |

### Telegram messages

Urgent-chat messages are marked **urgent**; everything else goes to
`status_chat_id` (or `chat_id` if that isn't set).

| Message | Meaning | Action |
|---|---|---|
| `bls-bot started - N account(s) …` | Service started or restarted | If unexpected, check `journalctl` for the crash |
| `[acc] monitor running - session warm.` | That account is logged in and polling (also sent after every rebuild) | None |
| **`[acc] NEW SLOTS: …  Open: <link>`** | New slots seen from that account | Book now |
| `[acc] CAPTCHA / verification step (human needed) (#n) …` | A number-grid/CAPTCHA step was served | Check the site by hand if it repeats |
| `[acc] session expired (#n) …` | Session expired; the tool will log in again | If it repeats, run bootstrap for that account |
| **`[acc] blocked by the site (#n) …`** | A hard bot-detection block | No further login attempts are made while this persists; investigate by hand |
| **`[acc] rate-limited by the site (#n) …`** | The portal asked to slow down | Same as blocked: back off, don't shorten intervals |
| `[acc] poll failed (…) - retrying with backoff.` | Other error (network/timeout/crash); retrying | Check `journalctl` if it repeats |
| **`[acc] monitor task STOPPED unexpectedly …`** | A bug stopped that account | Restart the service; report the error |
| `heartbeat: bls-bot alive - x/y account task(s) running …` | Periodic proof of life; lists any stopped accounts | If x < y, restart |

A transient site overload (5xx) is deliberately **silent** - logged, not
alerted - see [§5.6](#56-when-things-go-wrong).

### Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `check-config` shows `!` lines | TODO values not filled in | Do the recon; fill in `config.yaml` |
| Bootstrap says "session did not stick" | Login incomplete, or the login-form selector doesn't match the real page | Log in fully before pressing Enter; fix `LOGIN_FIELD_SELECTOR` in `bls_site.py` from the real HTML |
| "CAPTCHA / verification step" alerts right from the start | A default signature in `needs_human`/`blocked` matches a normal page | Check `state/<account>/snapshots/` (if an unrecognised-empty snapshot was saved) or capture the real page; override the signature in `config.yaml`'s `signatures:` section |
| Polls succeed but never find slots, even when the site shows some | Wrong `slot_selector` or `check_url` | Re-check against the saved HTML of the real calendar; look in `state/<account>/snapshots/` for what the tool actually saw |
| No Telegram messages at all | Wrong token or chat id, or the bot isn't in the group | Look for `[telegram error]` in `journalctl` |
| Service restarts every 30 s | Config error, or Chromium can't start | `journalctl -u bls-bot -n 50`; `playwright install-deps chromium` |

### File map

| File | Role |
|---|---|
| `bls_bot/orchestrator.py` | One task per account, heartbeat, dead-task alerts, SIGTERM handling |
| `bls_bot/poller.py` | Per-account loop: fetch → classify outcome → alert/retry → diff → random sleep; slot-history log |
| `bls_bot/bls_site.py` | Warm login (decoy-proof), the `PollProblem` outcome taxonomy, slot reading |
| `bls_bot/browser.py` | Chromium launch; one isolated context per account |
| `bls_bot/session_store.py` | Per-account state paths; seen-slot memory; `SlotHistory` lifetime log |
| `bls_bot/notifier.py` | Telegram sending, urgent/status chat routing (errors logged, token hidden) |
| `bls_bot/config.py` | Config loading, validation, TODO report, default page-text signatures |
| `bls_bot/humanize.py` | Random delays |
| `bls_bot/booker.py`, `bls_bot/captcha.py` | Intentional stubs: scope boundary (§8) |
| `scripts/bootstrap_session.py` | One-time manual login per account (decoy-proof, like `bls_site.py`) |
| `scripts/capture_traffic.py` | Recon: records the portal's background requests |
| `tests/` | Unit tests + browser tests against a local fake portal; HTML fixtures |
| `ops/` | VPS setup script, systemd unit |
