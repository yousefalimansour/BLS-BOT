# REPOS.md: what the researched BLS projects are worth to us

> **Source:** the team's research sheet (11 entries: 8 code repos/snippets,
> 1 Scribd document, 1 YouTube video, 1 promo repo).
> **Reviewed 2026-12-02:** I cloned each repo at its latest commit and read
> the code. **None of it was run.** I also made one anonymous request to
> the Mauritania portal's public homepage to identify the platform
> ([§2](#2-what-the-mauritania-portal-itself-told-us)).
> **Updated 2026-12-03:** all five P0 items and three P1 items below are now
> implemented and tested (see each row's Status column), using the real
> `check_url` and no-slot text confirmed from a live screenshot of the
> portal the same day.
> **Scope rules applied:** [CLAUDE_PROMPT.md](../CLAUDE_PROMPT.md) Part 4 (no
> auto-booking, no captcha solving, no anti-detection, polling at 30 s or
> slower). Related: [PROJECT.md](PROJECT.md).

## TL;DR

- **Nothing to copy wholesale.** No repo has working, current, multi-account
  code for Mauritania. Two are simulations or drafts, one is old Selenium,
  and one hides its real code.
- **The real value is knowledge of the BLS platform:** page texts,
  selectors, URL patterns and traps, from people who drove the Egypt,
  Turkey, Algeria and China portals. Plus a handful of monitoring patterns
  that fit our scope.
- **The three things flagged here as needing a code change are now done**
  ([§4, P0](#4-features-worth-adopting-in-scope), shipped 2026-12-03):
  1. Decoy login fields can no longer fool the login check.
  2. The two over-broad challenge keywords were replaced with specific,
     confirmed real block text (a live 403 from the actual portal, §2).
  3. Rate-limit, block and overload pages each get their own alert routing
     and backoff policy, never a forced extra login attempt while blocked.
- **The biggest open question still stands**, raised by these repos: on the
  BLS "Global" platform the calendar sits behind a form that can show a
  **number-grid captcha**. A 2026-12-02 live screenshot of the Mauritania
  login page showed none visible there, but whether one appears on the
  *slot-selection* page itself (the one the bot actually polls) is still
  unconfirmed. If it shows up often, unattended polling isn't possible
  within scope and the design becomes human-in-the-loop (PROJECT.md §7,
  option b). This is recon question Q6 and the next thing to confirm.

---

## 1. All sources at a glance

| # | Source | What it really is (verified in code) | Portal | Last commit | Verdict |
|---|---|---|---|---|---|
| 1 | [ahmed2007gg/bls-algeria-booking-bot](https://github.com/ahmed2007gg/bls-algeria-booking-bot) | ~300-line single file: login, guessed selectors, auto-fill + submit, Telegram commands | Algeria · Global (`/DZA/`) | 2026-04-03 (3 commits) | **One idea** (Telegram commands); skip the rest |
| 2 | [serkanince/BLSVisaCheckerBOT](https://github.com/serkanince/BLSVisaCheckerBOT) | The most complete one: Node + Selenium, real flow down to the Kendo calendar, OCR captcha solver | Turkey · Global (`/Global/`) | 2026-08-24 (34) | **Best reference** for platform knowledge; a few ideas |
| 3 | [GitLab snippet 2528667](https://gitlab.com/-/snippets/2528667) | 160-line Selenium script with 2captcha + undetected_chromedriver + auto-book | UK · old `blsspainvisa.com` | code ~2023 | **Skip**; one idea (two Telegram chats) |
| 4 | [SoftwaresHug/BLS-Algeria-Selfi-Bypassing-Slot](https://github.com/SoftwaresHug/BLS-Algeria-Selfi-Bypassing-Slot) | Neatly organised but **untested draft**: state machine, audit log, human approval gates; selectors are guesses | Algeria | 2026-11-14 (1) | **Ideas** (logged-in marker, state model, snapshots) |
| 5 | [nagatoara4/bls-algeria-appointment-engine](https://github.com/nagatoara4/bls-algeria-appointment-engine) | Telegram control panel over **randomly generated fake slots**; the real layer is all TODO; stealth hooks | Algeria (`algeria.blsinternational.com`) | 2026-11-08 (6) | **Two ideas** (cross-account dedupe, hit log); skip the rest |
| 6 | [itsmaarouf/bls-appointment-scripts-helper](https://github.com/itsmaarouf/bls-appointment-scripts-helper) | Tampermonkey userscripts, 2022–23 | Morocco · old platform | 2023-02-02 (33) | **Reference** (error-page list, slot-lifetime anecdote) |
| 7 | [MrZaKaRiA/blsspainappointement](https://github.com/MrZaKaRiA/blsspainappointement/blob/main/auto%20log%20BLS.txt) | 172-line login-helper userscript | Algeria + China · Global | 2024-07-22 (1) | **Reference** (decoy login fields, login IDs). ⚠ contains leaked credentials |
| 8 | [Firoo02/Firoo-BLS](https://github.com/Firoo02/Firoo-BLS) | 154-line Python + Playwright notify-only watcher, manual login, stops on rate limit | Egypt · Global (`/Global/`) | 2026-11-30 (6) | **Closest to our scope**: adopt several ideas |
| 9 | [pydev-y/spain-visa-appointment-bot](https://github.com/pydev-y/spain-visa-appointment-bot) | Promo README + 45-line `main.py` importing a `controllers/` package that isn't in the repo | unknown | 2026-02-10 (7) | **Skip** (no code to learn from) |
| 10 | Scribd "AUTO" | Paywalled; code not visible | Morocco | — | **Not reviewed** |
| 11 | YouTube demo | Promo video for #9 | — | — | **Skip** |

## 2. What the Mauritania portal itself told us

One anonymous `GET https://spain-mauritania.blsinternational.com/` with a
plain HTTP client (no login, no disguise):

- **HTTP 403 from Cloudflare** (`Server: cloudflare`, a `__cf_bm`
  bot-management cookie for `blsinternational.com`).
- The body is a BLS page: *"Unusual activity detected - We noticed
  something unusual on your account. Status: Requires verification.
  Reference: BLS-SEC-014"*. It also includes Cloudflare's JavaScript
  detection script `/cdn-cgi/challenge-platform/scripts/jsd/main.js`.

What this means for us:

| Implication | Action |
|---|---|
| The portal has Cloudflare bot management in front of it. Non-browser clients are refused outright. | Expected. Our tool uses a real Chromium. Test **from the VPS** early: datacenter IPs get challenged more than home connections. |
| We now know one real block-page signature: `Unusual activity detected`, `Requires verification`, `BLS-SEC-`. | Add it to challenge detection as **BLOCKED** (P0-2). |
| Cloudflare's `jsd/main.js` is typically injected into **ordinary** pages too, not just challenges. Our hint `challenge-platform` would then fire on every normal page. | Remove `challenge-platform` as a plain substring hint (P0-2). Confirm in recon. |
| A future JSON-endpoint poll (task 5) via `context.request.get()` doesn't run JavaScript and may be refused like curl was. | If recon finds a slot-data endpoint, test whether it works from `context.request` or only from inside the page. |
| The platform is still **unknown**: the 403 page shows nothing about it. | Recon in a real browser: look for `/Global/` or a country code path (`/MRT/`?), Kendo widgets, and the decoy login fields. |

## 3. BLS platform knowledge (verify each item in recon)

These repos cover **two generations** of BLS portals:

- **Old platform** (2022–23, `blsspainvisa.com`, `blsspainmorocco.com`): slot
  dates sit in a JavaScript variable `available_dates` in the page source.
  Plain jQuery forms (`#app_date`, `.day.activeClass`).
- **"Global" platform** (2024–26, `*.blsspainglobal.com` for Egypt, Turkey
  and Algeria, and `spain.blscn.cn`): paths like `/Global/...` or
  `/<CC>/...` (`/DZA/`, `/CHN/`), with **Kendo UI** widgets everywhere.
  Mauritania's recent "update" (meeting notes) could well be a move to this
  platform.

| Finding | Seen in | Use in our project |
|---|---|---|
| **URLs (Global):** `/Global/Account/LogIn`, `/Global/home/index`, `/Global/appointment/newappointment` (Book Now), `/Global/bls/visatype`, `/Global/bls/visatypeverification`, `/Global/appointmentdata/MyAppointments` | serkanince `config.js:8-12`; Firoo `firoo_bls.py:28-29` | Candidates for `login_path` / `check_url` |
| **Country variants:** `/DZA/account/login?returnUrl=/DZA/bls/VisaTypeVerification`, `/CHN/Account/LogIn?ReturnUrl=/CHN/blsAppointment/ManageAppointment` | MrZaKaRiA `@match` lines 6-10 | The notes' **"Manage"** page is plausibly `blsAppointment/ManageAppointment` |
| **Decoy login fields:** the login form has **10 copies** of the inputs (`UserId1…UserId10`, `Password1…Password10`); only one is visible. Kendo forms also have hidden duplicate copies. | MrZaKaRiA lines 44-97; Firoo `firoo_bls.py:80-81` ("Several hidden copies of the form exist") | **P0-1:** our `.first.is_visible()` login check may pick a hidden decoy |
| **Login flow:** email → `#btnVerify` → captcha popup → hidden `#CaptchaData` gets a value → `#btnSubmit` | MrZaKaRiA lines 102-138 | If Mauritania matches, **login has a captcha** → automatic re-login can't work; manual bootstrap is the only way |
| **Number-grid captcha** text: `Please select all boxes`. Appears after "Verify Selection" or after submitting the visa-type form. | Firoo `:102-103, :115`; serkanince `app.js:645, :893` | Outcome **NEEDS_HUMAN** (P0-3). Never solved by us. |
| **Visa-type form** (Kendo dropdowns): Location → Visa Type → Visa Sub Type → Appointment Category → Submit. Categories `Normal`, `Premium` (paid lounge, with a confirmation modal "Premium Lounge … optional service"), and `Prime Time` (Egypt) | Firoo `:79-108`; serkanince `config.js:15-21`, `app.js:568-569` | Explains the notes' Normal/Premium. A category filter (P2). |
| **Slots open:** the label `Appointment Slot` appears on the page | serkanince `app.js:945-946` | Positive signal for "slot page reached" |
| **No slots:** `No Appointments Available` / `no slots are available` | Firoo `:113`; SoftwaresHug `booking_service.py:24` | The **no-slot signature** for task 3 (P0-5) |
| **Calendar (Kendo):** the datepicker `input.k-input[data-role="datepicker"]` exists in several copies (use the visible one). Dates are `.k-calendar a.k-link[data-value]`; a parent `td.k-state-disabled` means unavailable; a **green background** means the day has slots. | serkanince `app.js:976-989, :1093-1131` | Candidate `slot_selector` = `td:not(.k-state-disabled) a.k-link[data-value]`, then check the colour |
| **Kendo date trap:** Kendo writes `data-value` with JavaScript's **zero-based month** (`2026/11/5` = 5 **Dec** 2026) | Kendo convention; verify on the real page | Our `date_attribute` parsing must add 1 to the month if confirmed |
| **Overload page:** `Application Temporarily Unavailable` (the Turkey bot waits 10 s and refreshes) | serkanince `app.js:33-48` | Outcome **OVERLOADED**: short, quiet backoff (P0-3) |
| **Rate limit:** `Too Many Requests` / `excessive requests` | Firoo `:93-94, :111-112` | Outcome **RATE_LIMITED**: stop that account and alert (P0-3) |
| **Server error pages** (by title): `504 Gateway Time-out`, `502 Bad Gateway`, `503 Service Temporarily Unavailable`, `Service Unavailable`, `500 Internal Server Error`, `Database error`, `403 Forbidden`, `Scheduled maintenance is under progress` | itsmaarouf `Auto_Page_Reload…js:17-19`; MrZaKaRiA `:34-35` | Classify by **HTTP status + title** → OVERLOADED or BLOCKED |
| **Possible extra steps:** OTP at login (Algeria draft, unverified); **selfie/liveness check** during booking (Algeria); booking confirmation **email that must be accepted** (Egypt) | SoftwaresHug `auth_service.py:69-84`, `verification_service.py`; Firoo README | Check in recon. A selfie step would mean booking isn't the "one click" the notes describe. |

**Data points for the race math** (PROJECT.md §6). These are anecdotes,
not measurements:

- Morocco, 2022: *"Appointments are only available for a few minutes and
  usually disappear for weeks"* (itsmaarouf README). Slot lifetime in
  **minutes** means a person reacting to an alert has a chance.
- Egypt, 2026: *"Sessions expire quickly; you'll have to log in / solve the
  number grid by hand several times a day"*, at one check per hour (Firoo
  README). If that holds for Mauritania, **warm sessions won't stay warm on
  their own**: expect manual re-logins.

## 4. Features worth adopting (in scope)

### P0: change before the first live run — **all five done, 2026-12-03**

| # | Feature | Taken from | Why | Where in our code | Status |
|---|---|---|---|---|---|
| P0-1 | **Visible-only login detection.** Scans for the first genuinely *visible* email/password field, never `.first` of all matches. | MrZaKaRiA (10 decoy copies), Firoo (`label.form-label:visible`) | With decoys, `.first` can be a hidden copy: `is_visible()` returns False → "session looks valid" by mistake, and `fill()` on a hidden decoy times out | `bls_site.py`: `LOGIN_FIELD_SELECTOR`, `_first_visible`, `_login_form_visible`; same fix in `scripts/bootstrap_session.py` | **Done**, tested against a fixture with a hidden decoy copy |
| P0-2 | **Specific block signatures instead of loose keywords**, plus HTTP status (403/429/5xx). The real Cloudflare block text was captured live (§2): `unusual activity detected`, `bls-sec-`, `requires verification`. Bare `captcha` and `challenge-platform` dropped (too broad). | §2 (live portal), Firoo, serkanince | `captcha` matches a normal captcha widget (confirmed earlier); `challenge-platform` is injected into ordinary Cloudflare-protected pages too | `config.py`: `DEFAULT_SIGNATURES["blocked"]`; `bls_site.py`: `_raise_for_page` | **Done** |
| P0-3 | **Separate outcomes per poll**, each with its own reaction: `RateLimited`/`SiteBlocked` → urgent alert, back off, **never** force a fresh login while it lasts; `SiteOverloaded` (5xx/"Temporarily Unavailable") → short quiet retry, no alert, no backoff growth; `ChallengeDetected` → alert, escalate to a fresh login after repeats. | Firoo `check_one()` return codes; serkanince exit-code classification idea (`main.js:79-85`) | At drop time overload is normal and shouldn't page anyone or cost a login attempt; a block/rate-limit should alert loudly but also never waste a login attempt fighting it. | `bls_site.py`'s `PollProblem` hierarchy; `poller.py`'s single outcome-driven handler | **Done** |
| P0-4 | **Positive logged-in marker** (e.g. a visible `Logout` link) instead of "no login form visible" | SoftwaresHug `auth_service.py:20, 46-52` | Absence of a form is fooled by decoys, late rendering and error pages. A positive marker isn't. | `bls_site.py`: `_is_logged_in`, `site.logged_in_selector` (optional config key) | **Done** (opt-in; real marker still needs recon) |
| P0-5 | **No-slot signature** `No Appointments Available` / `no slots are available` | Firoo `:113`; SoftwaresHug | This is task 3: tell "empty" apart from "page changed" | `config.py`: `DEFAULT_SIGNATURES["no_slots"]`; `bls_site.py`: `_empty_result` | **Done**, plus the real Mauritania text ("No slots available right now", confirmed live 2026-12-02) and a diagnostic snapshot (HTML+screenshot) when an empty page matches no known signature |

### P1: soon after go-live

| # | Feature | Taken from | Why | Status |
|---|---|---|---|---|
| P1-1 | **Snapshot on unknown page:** save HTML + screenshot to `state/<account>/snapshots/` when a page matches none of the known outcomes | SoftwaresHug `audit_service.py:72-76` (receipt screenshot) | Portal updates break selectors silently; a snapshot makes the fix a 5-minute job and doubles as recon material | **Done** (`bls_site.py`'s `_snapshot`) |
| P1-2 | **Telegram commands for admins:** `/status` (per-account state, last poll, last alert), `/pause <acc>`, `/resume <acc>`, restricted to an allowlist of chat IDs | ahmed2007gg `:258-283` (admin-ID check); nagatoara4 `/status`, `/stopall` | Admins can see and control the tool from their phones without SSH; pause an account during manual booking (avoids the session clash in PROJECT.md §7) | Not done (needs a Telegram bot command listener, a bigger addition) |
| P1-3 | **One alert per drop across accounts:** merge slots by `(date, slot)` before alerting | nagatoara4 `real_bls.py:196-204` (`swarm_scan` dedupe) | With N accounts the same drop currently sends N identical alerts | Not done |
| P1-4 | **Slot history log:** append first-seen / last-seen per slot (JSONL) | nagatoara4 `hits` table (`db.py:44`) | Measures **slot lifetime**, the number that decides the human-vs-auto debate (PROJECT.md §6) | **Done** (`session_store.py`'s `SlotHistory`, `state/<account>/slot_history.jsonl`) |
| P1-5 | **Two Telegram chats:** urgent (`NEW SLOTS`, stopped, blocked) vs status (warm, backoff, heartbeat) | GitLab snippet `:9-10, :38-46` | Keeps the alert group quiet so real alerts aren't ignored | **Done** (`notifier.py`'s `urgent` parameter, `telegram.status_chat_id`) |

### P2: later / depends on recon

| # | Feature | Taken from | Why |
|---|---|---|---|
| P2-1 | **Human hand-off mode:** a persistent, visible browser per admin. When a captcha/grid or a slot appears, alert and *wait for the person in that same window* (up to N minutes), then continue | Firoo `wait_for_human()` `:68-77`, `launch_persistent_context(headless=False)` `:127` | Exactly PROJECT.md §7 option (b). Required if the number grid appears often (TL;DR). The click stays human. |
| P2-2 | **Explicit per-account state:** `WARM`, `POLLING`, `BACKOFF`, `NEEDS_HUMAN`, `RATE_LIMITED`, `BLOCKED`, `BOOKED` | SoftwaresHug `state_machine.py` | Feeds `/status` and the heartbeat. `BOOKED` stops polling an account that's done. |
| P2-3 | **Category filter** (Normal / Premium / Prime Time) | serkanince `CHECK_PREMIUM`; Firoo `CATEGORIES` | If the client only wants one type (PROJECT.md Q4) |

### Already covered by our code (nothing to take)

- **Failure streaks + exponential backoff:** ours already does what
  serkanince's scheduler does. Their block streak doesn't actually work
  ([§7](#7-corrections-to-the-sheet)).
- **Session saving:** ours saves the full Playwright `storage_state`
  (cookies + localStorage) and refreshes it. ahmed2007gg only saves cookies.
- **Jittered intervals and a ≥30 s floor:** already in `humanize.py` and
  `check-config`.

## 5. What we will not take, and why

The sheet lists some of these under "What We Benefit". They conflict with
the project's hard rules (CLAUDE_PROMPT.md Part 4). Changing that is a
decision for the client conversation (PROJECT.md §9), not a code change.

| Not taken | Where | Why not |
|---|---|---|
| **Captcha solving:** OCR on the number grid; paid solving service | serkanince `captchaSolver.js` (Tesseract); GitLab snippet `:49-90` (2captcha) | Defeating the site's challenges is out of scope. A captcha means NEEDS_HUMAN. |
| **Anti-detection:** undetected_chromedriver; overriding `navigator.webdriver` / `--disable-blink-features=AutomationControlled`; user-agent rotation; Camoufox; proxy per session | GitLab `:18, :118`; nagatoara4 `real_bls.py:55-80`; ahmed2007gg `:61-71`; pydev-y README | No disguise layer by design. If flagged, we stop and alert. |
| **Auto-booking, form filling, auto-submit** | ahmed2007gg `:167-212`; itsmaarouf (submit every 10 s); GitLab `:141-153`; SoftwaresHug `_check_and_lock_slot`; nagatoara4 `attempt_claim` | The client decision in PROJECT.md §9. Two authors admit it doesn't work well: the GitLab author calls it *"rather unreliable … better to try and book it yourself"*, and ahmed2007gg's selectors are marked *"for simulation"*. |
| **Tampering with page controls:** removing `entry-disabled`, re-enabling paste, swapping password inputs | serkanince `app.js:1331-1335`; MrZaKaRiA `:145-170` | Manipulates the site's own protections |
| **Aggressive polling:** 3 s minimum interval; 1 s reload loops on errors | nagatoara4 `monitor.py:23`; itsmaarouf `Auto_Page_Reload…js:16` | Breaks our ≥30 s floor. Reload loops during overload are exactly what gets IPs banned. |
| **Credentials in code or a plaintext database** | ahmed2007gg, MrZaKaRiA (in code); nagatoara4 (`accounts.password` in SQLite) | Ours stay in `config.yaml` (gitignored, `chmod 600` on the VPS) |

## 6. Security warnings

- **ahmed2007gg** has a hardcoded **Telegram bot token** in
  `bls_booking_bot.py:24`. The sheet doesn't mention it.
- **MrZaKaRiA** has what appear to be a **real email and password** in
  plain text (lines 22-24). The sheet already flags this; don't copy or use
  them.
- Don't run any of these repos with the client's accounts. They are
  untrusted code, and several send data to third parties (captcha services,
  hardcoded bots).

## 7. Corrections to the sheet

| Sheet says | What the code actually shows |
|---|---|
| serkanince: "streak system for errors **and blocks**, stops when errors repeat" | Only the **failure** streak works. `EXIT.BLOCKED` (20) is defined in `app.js:23` but **never set**: the exit code is only ever CRASH, SLOTS_FOUND or NO_SLOTS (`app.js:1530-1541`). So `main.js`'s block backoff and block limit never trigger. |
| serkanince: listed as a notify-only checker | It also **solves the number-grid captcha automatically** (OCR, `captchaSolver.js`) and strips `entry-disabled` from inputs (`app.js:1331-1335`). That's useful as a page reference, not as code for us. |
| ahmed2007gg: "random delays, cookie saving" | Also rotates user agents to "bypass bans" (README) and contains a **hardcoded Telegram token**. The slot detection `.day:not(.disabled)` is a guess (comment: *"For simulation"*). |
| itsmaarouf / GitLab: "read `available_dates` from page source" | That's the **old platform** (2022–23). The current Global portals use a Kendo calendar (serkanince), so this likely doesn't apply to Mauritania. Verify. |
| GitLab snippet: 2captcha and undetected_chromedriver as benefits | Both are out of scope (§5) |
| nagatoara4: "ready structure for parallel multi-account" | The structure is real, but the slots are random (`slots.py`), `USE_REAL = False`, and polling goes down to 3 s. Only the dedupe and hit-log ideas transfer. |

## 8. Per-source notes

**1. ahmed2007gg/bls-algeria-booking-bot.** A single async Playwright
script. It logs in with `input[name="Email"]` / `input[name="Password"]`,
gives up if `.g-recaptcha` is present, picks center and visa type from
`select[name=…]`, treats any `.day:not(.disabled)` as available, then
auto-fills applicant data and submits. A python-telegram-bot app offers
`/start_monitor`, `/stop_monitor` and `/status`, with an admin-ID check.
**Take:** the Telegram command pattern (P1-2). **Skip:** everything else
(guessed selectors, auto-booking, UA rotation).

**2. serkanince/BLSVisaCheckerBOT.** Node + Selenium, with a child process
per cycle and a scheduler (`main.js`) that reads exit codes. It walks the
real Turkey Global flow: home → Book Now → visa type (Kendo dropdowns by
visible label) → captcha → "Appointment Slot" check → opens the Kendo
calendar → scans up to 12 months for green, non-disabled dates → Telegram.
It handles the Premium lounge modal and "Application Temporarily
Unavailable". **Take:** the page knowledge in §3 and the
outcome-classification idea (P0-3). **Skip:** the OCR solver, input
tampering, and Selenium itself.

**3. GitLab snippet 2528667.** An old UK `blsspainvisa.com` script: it
solves hCaptcha via 2captcha at login and form steps, refreshes every 30 s,
parses `available_dates`, filters out early dates and tries to book. The
author says the booking part is unreliable. **Take:** two Telegram chats
(P1-5). **Skip:** the rest.

**4. SoftwaresHug/BLS-Algeria-Selfi-Bypassing-Slot.** A well-documented
skeleton (AGENTS.md, workflows, `src/` services) with status *"Awaiting
Code Approval"*, never run against the portal; its selectors are generic
guesses. Despite the name, the selfie step uses the real webcam with user
approval. **Take:** the positive logged-in marker (P0-4), the state model
(P2-2), and screenshots as an audit trail (P1-1). It also hints at possible
**OTP** and **selfie** steps to check in recon.

**5. nagatoara4/bls-algeria-appointment-engine.** An aiogram Telegram bot
with SQLite and Docker. `slots.py` generates fake slots, and `real_bls.py`
is TODO apart from a stealth context factory and a multi-account
`swarm_scan`. **Take:** cross-account dedupe (P1-3) and the hit log (P1-4).
**Skip:** the stealth hooks, 3 s polling, and plaintext password storage.

**6. itsmaarouf/bls-appointment-scripts-helper.** Morocco userscripts:
reload on error-page titles after 1 s, a siren when `.day.activeClass`
appears, `available_dates` parsing plus auto-fill and auto-submit every
10 s. **Take:** the error-page title list (P0-3) and the slot-lifetime
anecdote (§3). **Skip:** the reload loops and auto-submit.

**7. MrZaKaRiA/blsspainappointement.** A login helper for Algeria and
China: fills all ten `UserId`/`Password` copies, clicks `#btnVerify`, and
auto-submits once `#CaptchaData` is filled in by the person. **Take:** the
decoy-field and login-flow knowledge (P0-1, §3). **Skip:** the code. It
contains leaked credentials.

**8. Firoo02/Firoo-BLS.** The cleanest match for our philosophy. A visible
persistent Chrome profile; the person logs in by hand; it checks each
location/category hourly (minimum 30 min) for "No Appointments Available";
it alerts by beep, Windows toast and Telegram; it waits up to 15 min for a
person when the number grid or login shows; and it **stops completely** on
"Too Many Requests". Its README is honest about limits: sessions expire
quickly, and it never books. **Take:** P0-1, P0-3, P0-5 and P2-1. Its
interval is far slower than ours (hourly vs 45–90 s), so its "rarely
blocked" experience doesn't transfer automatically.

**9. pydev-y/spain-visa-appointment-bot.** `main.py` reads
`accounts.txt` / `proxies.txt`, sleeps until 08:45 Pakistan time, and calls
a `controllers` module that isn't published (most likely sold separately).
Nothing to take.

**10–11. Scribd "AUTO", YouTube demo.** No accessible code (paywall /
promo for #9). Not reviewed; the sheet's assessment stands.

## 9. Recon checklist additions

Add these to the session with the test account (RECON-CHECKLIST.md):

- [ ] **Platform:** do URLs contain `/Global/` or a country code? Are there
      Kendo widgets (`k-dropdown`, `k-calendar`)?
- [ ] **Decoy fields:** how many `UserId*` / `Password*` inputs are on the
      login page, and which attribute marks the visible one?
- [ ] **Login captcha:** does login go through `#btnVerify` → number grid →
      `#CaptchaData`? (If yes: no automatic re-login, ever.)
- [ ] **Logged-in marker:** the exact visible element that only exists when
      logged in (e.g. `Logout`).
- [ ] **How often the number grid appears** at "Verify Selection" or after
      the visa-type form: every time, sometimes, or never once logged in?
      **This decides between unattended polling and human hand-off.**
- [ ] **Is there a stable URL** that shows the calendar or the "No
      Appointments Available" message without refilling the visa-type form?
      (That decides what `check_url` can be.)
- [ ] **Texts:** the exact no-slot message, the "Appointment Slot" label, and
      the rate-limit and overload pages (save their HTML as fixtures).
- [ ] **Calendar:** does `data-value` use a zero-based month? What colour or
      class marks a day with slots?
- [ ] **Cloudflare:** does `cdn-cgi/challenge-platform` appear on normal
      pages? Does the VPS IP get the BLS-SEC page in a real browser?
- [ ] **Booking path (documentation only):** is there an OTP, a selfie step,
      or a confirmation email after booking?

## 10. Proposed next steps

1. ~~**Now, no account needed:** implement P0-1 through P0-5 with fixture
   tests.~~ **Done 2026-12-03** — all five shipped and tested (82 passing
   tests), plus P1-1, P1-4, and P1-5. `check_url` and the real no-slot text
   are confirmed from a live screenshot and wired in as defaults.
2. **During recon:** run the §9 checklist. Save real pages as fixtures,
   especially the slot-selection page's real HTML (for `slot_selector`) and
   whether a captcha/number-grid shows up there (Q6 - the deciding
   question for step 3 below).
3. **After recon:** wire in the real `slot_selector`/`date_attribute`, then
   decide between unattended polling and human hand-off (P2-1) based on how
   often the number grid appears on the slot page. Update PROJECT.md
   accordingly.
4. **After go-live:** the remaining P1 items (P1-2 Telegram commands, P1-3
   cross-account dedupe) and P2 items, prioritized by what the first live
   week actually needs.
