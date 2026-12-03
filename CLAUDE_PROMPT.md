# CLAUDE_PROMPT.md — hand-off prompt for Claude

Copy everything below the line into Claude (Claude Code, or claude.ai with
this folder attached). Part 2 is already partly filled from a 2026-12-02
live screenshot (marked **CONFIRMED**); fill the remaining placeholders with
your recon findings before pasting. If any are still missing, tell Claude to
ask you rather than guess.

---

## Part 1 — Project brief

You are completing a tested, mostly-built Python project: a 24/7 monitor
for the BLS Spain–Mauritania visa-appointment portal
(https://spain-mauritania.blsinternational.com/). It logs into several admin
accounts the owner controls, keeps warm browser sessions, polls the
appointments calendar politely at randomized intervals, classifies every
poll outcome (slots / no-slots / blocked / rate-limited / overloaded / needs
a human), and sends a Telegram alert the moment new slots appear — so a
human can open the page and book within seconds.

Environment: Python 3.10+, Playwright **async** API, plain Chromium. Repo
state right now:

- All modules compile; `python -m pytest tests/ -q` passes (82 tests; the
  browser tests in tests/test_bls_site.py and tests/test_capture_traffic.py
  run Chromium against a local fake portal and skip without Chromium).
- Full project documentation: `docs/PROJECT.md` (how it works, requirement
  mapping, scope). What other public BLS projects teach us, already applied:
  `docs/REPOS.md`.
- `python -m bls_bot check-config` validates config and lists every unfilled TODO.
- Two real values are confirmed from a live screenshot (Part 2) and already
  wired into `config.example.yaml`: the check page and the no-slot text.
  Everything else BLS-specific is still a TODO.
- `bls_bot/booker.py` and `bls_bot/captcha.py` are **intentional stubs** (see Part 4).

Read before changing anything:
`README.md` (architecture + scope rules), `docs/PROJECT.md` §5 (how polling
and outcome classification work), `RECON-CHECKLIST.md` (what recon covers),
`bls_bot/config.py` (config model, default page-text signatures),
`bls_bot/bls_site.py` (login + the `PollProblem` outcome taxonomy — the code
you will most likely touch), `bls_bot/poller.py` (per-account loop, how each
outcome is handled).

Module map:

| File | Role |
|---|---|
| bls_bot/orchestrator.py | one poller task per account, SIGTERM handling, heartbeat task, dead-task alerts |
| bls_bot/poller.py | fetch → classify outcome → alert/backoff per outcome → diff → jittered sleep; slot-history log |
| bls_bot/bls_site.py | SiteSession: decoy-proof warm login, `PollProblem` outcome taxonomy, slot extraction |
| bls_bot/browser.py | Chromium launch; per-account isolated contexts |
| bls_bot/session_store.py | per-account state paths; seen-slots diff memory; `SlotHistory` lifetime log |
| bls_bot/notifier.py | Telegram alerts, urgent vs. status chat routing (format_alert is pure → unit-tested) |
| bls_bot/config.py | YAML load + validation + recon report + default page-text signatures |
| bls_bot/humanize.py | jittered delays, brief pause |
| scripts/bootstrap_session.py | one-time manual headed login per account (decoy-proof), saves session |
| scripts/capture_traffic.py | recon: records XHR/fetch traffic, summarizes likely endpoints |
| ops/vps-setup.sh | VPS venv + deps + chromium install |
| ops/systemd/bls-bot.service | 24/7 service unit (edit User= and WorkingDirectory= first) |

## Part 2 — Recon findings (fill in the rest; ask the user if any are missing)

- Login URL: `<PASTE>` (a 2026-12-02 screenshot showed a plain Email+Password
  form reached from the bare domain, no visible captcha — but the exact path
  was cut off in that screenshot; confirm it)
- Test account email: `<PASTE>` (test account ONLY — never a production admin account)
- Appointments/Manage page URL while logged in: **CONFIRMED**
  `https://spain-mauritania.blsinternational.com/manage-appointments`
  (reached via Manage → an existing appointment's "More actions" →
  "Continue to slot selection"; the account needs an appointment
  application already created for this to show the calendar — see
  `docs/PROJECT.md` §7 step 2)
- What the page shows when there are NO slots: **CONFIRMED** — "No slots
  available right now" / "We've saved your appointment details. New slots
  are added regularly." (already the default `no_slots` signature)
- DOM snippet of an available slot element: `<PASTE>` (still needed — the
  screenshot shows pill-shaped time buttons grouped under "Normal"/"Premium"
  headers with a calendar day-picker to the left, but the real class names
  need the live DOM — right-click a time → Inspect)
- CAPTCHA / protection type, and on which step: `<PASTE>` — specifically:
  **does a number-grid/CAPTCHA appear on the slot-selection page itself**
  (not just login)? This decides whether unattended polling is viable at all
  or whether the human hand-off mode is needed (`docs/PROJECT.md` §7, §9 Q6).
- JSON/XHR slot-data endpoint from scripts/capture_traffic.py: `<PASTE or NONE>`

## Part 3 — Tasks, in order, each with acceptance criteria

The outcome classification itself (slots / no-slots / session-expired /
needs-human / blocked / rate-limited / overloaded) is already implemented
and tested in `bls_site.py`'s `PollProblem` hierarchy, with the real
`check_url` and no-slot text wired in. The tasks below are what real DOM
access still requires.

1. **Config.** Create `config.yaml` from `config.example.yaml` using Part 2.
   Accept: `python -m bls_bot check-config` exits 0 with no `!` lines.
   Never commit `config.yaml`, `state/`, or any credentials.

2. **Login verification.** Locally, headed (`settings.headless: false`), run
   `python scripts/bootstrap_session.py --account <name>` and log in by hand
   in the opened window. If the auto-detected email/password locators miss
   the real form, fix `LOGIN_FIELD_SELECTOR`/`PASSWORD_FIELD_SELECTOR` in
   `bls_site.py` using stable attributes from the real DOM (never guessed
   ones) — both `SiteSession` and `bootstrap_session.py` already scan past
   hidden decoy copies, so a login page with several duplicate fields (seen
   on other BLS portals) isn't itself a reason to change the selector. If
   the real page offers a stable "only visible when logged in" element
   (e.g. a Logout link), set `site.logged_in_selector` to it — stronger
   than the default "no login form visible" check.
   Accept: a second bootstrap run reports "saved session looks valid";
   `state/<account>/storage_state.json` exists; `bls_bot accounts` shows it.

3. **Slot parsing.** Replace the placeholder `slot_selector`/`date_attribute`
   with the real ones from Part 2's DOM snippet. Each account needs its
   appointment application already created (see Part 2's confirmed
   check_url note) so the calendar actually renders.
   Accept: a 30-minute headed run with the test account (`python -m bls_bot
   run`) produces zero false alerts; if slots happen to appear, the alert
   text lists correct dates and slot labels; `state/<account>/snapshots/`
   stays empty (a non-empty snapshot means the no-slot text or selector
   doesn't match what the real page shows — see `docs/PROJECT.md`
   troubleshooting).

4. **Confirm or tune the signatures.** If Part 2 found a real captcha/block
   page that the built-in `signatures:` defaults in `config.py` don't catch
   (or that over-match), override the relevant category in `config.yaml`'s
   `signatures:` section — no code change needed for wording changes.
   Accept: the 30-minute run in task 3 shows no false "CAPTCHA" / "blocked"
   classifications on ordinary pages.

5. **Decide polling mode based on Part 2's captcha finding (Q6).** If a
   number-grid/CAPTCHA appears often on the slot-selection page itself (not
   just at login), unattended polling can't reliably work — implement the
   human hand-off mode from `docs/PROJECT.md` §7/§9 (a persistent, visible
   per-admin browser) instead of proceeding to task 6 as-is. If it doesn't
   appear there, continue normally.
   Accept: documented decision in `docs/PROJECT.md` §9, code matches it.

6. **JSON endpoint — only if Part 2 found one.** Switch
   `fetch_availability()` to `self._context.request.get(url)` parsing JSON,
   keeping the HTML path as fallback on request failure.
   Accept: unit test against a recorded JSON fixture (copy `json_preview`
   from a traffic log); one page render fewer per poll.

7. **Alerts end-to-end.** Put the real bot token + chat id (and optionally
   `status_chat_id`) in config and verify message delivery to both.
   Accept: "monitor running - session warm" per account on start; a
   heartbeat Telegram ping arrives after `settings.heartbeat_hours`
   (temporarily set it to 0.01h ≈ 36s to test, then restore 6).

8. **Deploy.** `bash ops/vps-setup.sh` on the VPS; edit User=/WorkingDirectory=
   in the systemd unit; install it.
   Accept: `systemctl is-active bls-bot` for 24h; `journalctl -u bls-bot -f`
   shows regular polls, no alert spam, no forced relogin loops during a
   block/rate-limit; exactly one `storage_state` per account under `state/`.

9. **Tests stay green.** Add tests for everything you change (HTML/JSON
   fixtures, never the live site).
   Accept: `python -m pytest tests/ -q` all pass at the end; run
   `python -m bls_bot check-config` once more.

## Part 4 — Hard rules (design decisions, not gaps to fix)

- **`bls_bot/booker.py` and `bls_bot/captcha.py` stay stubs.** They are
  deliberate, documented scope boundaries (see their docstrings and README
  "Scope line"): no automated booking click, no CAPTCHA/challenge solver,
  no end-run around them via other modules. Whether to automate the booking
  click is a scoping decision to be made openly between the developer and
  the client, priced with the account-burn risk — not something to slip
  into the codebase. If asked, say so and continue with the monitoring tasks.
- **No anti-detection stack.** No Camoufox, no rebrowser patches, no stealth
  injection, no proxy rotation, no fingerprint work. Plain Playwright
  Chromium; when the site flags a session, the correct behavior is alert +
  exponential backoff (already implemented in poller.py), never fighting
  the site.
- **Rate floor.** Jittered polling stays ≥ 30s unless the user explicitly
  says otherwise. Sessions are reused; never re-login per poll. Login
  attempts are the scarcest, most monitored resource.
- **Fail loud.** Every challenge, login failure, and poll error alerts the
  user and backs off — never silently swallowed, never retried in a loop.
- **Respect the architecture.** One isolated context per account, diffed
  alerts (no duplicates), heartbeat on schedule, graceful SIGTERM shutdown.

## Part 5 — Definition of done

- [ ] `python -m pytest tests/ -q` — all green, including new fixture tests
- [ ] `python -m bls_bot check-config` — exit 0, no `!` lines
- [ ] bootstrap_session round-trip verified on a test account
- [ ] 30-minute headed run: correct alert behavior, no false positives, heartbeat received,
      `state/<account>/snapshots/` stays empty
- [ ] Q6 (captcha on the slot-selection page) answered and the polling-mode
      decision documented in `docs/PROJECT.md` §9
- [ ] VPS: systemd service running cleanly for 24h, no alert spam, no forced
      relogin loop during a block/rate-limit
- [ ] README / docs/PROJECT.md updated wherever behavior changed
- [ ] booker.py / captcha.py still raise NotImplementedError with docstrings intact
