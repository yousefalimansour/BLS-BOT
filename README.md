# bls-bot — multi-account BLS slot monitor (skeleton)

A 24/7 monitor for the BLS Spain–Mauritania portal
(`https://spain-mauritania.blsinternational.com/`), built for the project in
the Mostaql meeting notes: one isolated browser session per admin account,
warm logins, polite randomized polling, and an instant Telegram alert the
moment new slots appear — so a human opens the page and books within seconds.

This repo **supersedes** the earlier single-account `bls-slot-monitor` draft.

Full project documentation (problem, requirement mapping, how it works,
scope, open questions): [docs/PROJECT.md](docs/PROJECT.md). What other public
BLS projects teach us, and what we take or reject from them:
[docs/REPOS.md](docs/REPOS.md).

## Status: recon partly done — one value still required

The code is complete and tested. A 2026-12-02 live screenshot confirmed the
real **check page** (`/manage-appointments`) and the real **no-slot text**
("No slots available right now") — both are already wired in below. Still
needed from recon: the exact **login path**, the **slot CSS selector** (the
real DOM of the Normal/Premium time buttons), and real account credentials.
Run the rest of [RECON-CHECKLIST.md](RECON-CHECKLIST.md), fill in
`config.yaml`, then `python -m bls_bot check-config` must finish with no `!`
issues.

## Architecture

```
config.yaml
    └── orchestrator ──── one poller task per account, heartbeat, dead-task alert
                            ├── isolated browser context (per-account storage_state)
                            ├── SiteSession: warm login + availability fetch
                            │     └── classifies every poll: slots / no-slots /
                            │         session-expired / needs-human / blocked /
                            │         rate-limited / overloaded
                            ├── SeenSlots: diff against last alert (no spam)
                            ├── SlotHistory: logs how long each slot stayed bookable
                            └── Telegram alerts, split into an urgent chat and a
                                quieter status chat
```

- **Warm sessions.** Login happens only when the stored session is invalid —
  per the notes it is the hardest, most rate-limited step, so no re-login per
  poll. State lives in `state/<account>/storage_state.json`, refreshed
  periodically so a restart doesn't force a fresh login.
- **Decoy-proof login detection.** BLS "Global" login pages can carry several
  hidden duplicate field sets; the real field is found by scanning for the
  first genuinely *visible* match, never trusting `.first` blindly (see
  `docs/REPOS.md` P0-1). An optional `site.logged_in_selector` (e.g. a
  Logout link) gives a positive "session is valid" signal, more reliable
  than "no login form visible" on an unrecognised page.
- **Every poll ends in one classified outcome**, each with its own reaction
  (`bls_bot/bls_site.py`'s `PollProblem` hierarchy):
  | Outcome | Alert? | Forces a fresh login? | Backoff |
  |---|---|---|---|
  | slots found | NEW SLOTS, urgent | no | resets |
  | no slots (matched signature) | no | no | resets |
  | no slots (unrecognised page) | no, but logged + a diagnostic snapshot saved | no | resets |
  | session expired | yes, status chat | yes | exponential |
  | needs a human (CAPTCHA/number-grid) | yes, status chat | after repeats | exponential |
  | blocked (bot detection) | yes, **urgent chat** | never (don't spend a login attempt while blocked) | exponential |
  | rate-limited | yes, **urgent chat** | never | exponential |
  | site overloaded (5xx, common at drop time) | no | never | short fixed retry, not counted as a failure |

  Page-text signatures for each category have sane built-in defaults (see
  `config.example.yaml`'s `signatures:` section) and can be extended per
  category without code changes once recon confirms the real wording.
- **Self-healing.** A crashed context or dead session is rebuilt from scratch;
  one account failing never affects the others.
- **Supervised tasks.** If an account task ever dies on an unexpected error,
  a Telegram alert fires immediately and the heartbeat reports `n/m account
  task(s) running` plus the stopped account names.
- **Diffing.** Alerts fire only for `(date, slot)` pairs never seen before.
- **Slot-lifetime log.** Every account appends to
  `state/<account>/slot_history.jsonl` how long each slot stayed bookable —
  the number that answers "can a human realistically act on the alert in
  time?" (see `docs/PROJECT.md` "Honest race math").
- **Polite pacing.** Every sleep is randomized (defaults 45–90s), plus a
  short pause after acting on a finding.
- **Heartbeat.** A "still alive" Telegram ping every `heartbeat_hours`
  (default 6) so silence is never ambiguous.
- **Two Telegram chats.** `telegram.chat_id` is urgent (NEW SLOTS, blocked,
  rate-limited, a task that stopped); an optional `telegram.status_chat_id`
  takes the quieter noise (session warm, retries, startup, heartbeat) so the
  urgent chat never gets drowned out. Leave `status_chat_id` unset and
  everything goes to one chat, same as before this existed.
- **Telegram failures are logged.** A rejected message (wrong token/chat id,
  HTTP error) or a network error is logged at ERROR level with the bot token
  redacted, never silently dropped. Messages are capped at 4000 chars.

## Commands

```bash
python -m bls_bot check-config    # validate + lists every remaining TODO (recon report)
python -m bls_bot accounts        # list accounts and whether a session is saved
python -m bls_bot run             # the 24/7 monitor (Ctrl+C / SIGTERM to stop)

python scripts/bootstrap_session.py   # one-time manual login per account (headed window)
python scripts/capture_traffic.py     # recon: record XHR/fetch traffic while you browse
```

## Hand-off to Claude

[CLAUDE_PROMPT.md](CLAUDE_PROMPT.md) is a ready-to-paste prompt for a Claude
session to finish the setup with your recon findings: fill config, verify
login and slot selectors, optionally switch to a JSON endpoint, deploy to
the VPS. It also pins the scope line below so the two stubs stay stubs.

## Scope line — read before extending

Three things are deliberately **not** in this repo, and the gaps are marked
in the code itself:

1. **Auto-booking** (`booker.py` is an intentional stub). The notes ask for
   automatic booking; this repo alerts and a human books within seconds.
   Automating the grab is a scoping decision to make **openly with the
   client**, priced with the account-burn risk — not something to silently
   fill in.
2. **CAPTCHA/challenge solving** (`captcha.py` is an intentional stub).
   Challenges are backed off and alerted instead. No solver service is wired
   in.
3. **Anti-detection stack** — plain Playwright Chromium: no Camoufox /
   rebrowser patches / stealth injection, no proxy rotation. If the site
   flags a session, the tool fails loud (alert + backoff) rather than
   fighting the site. Understanding the detection literature is fine (see
   references below); building the evasion layer here is out of scope.

The honest consequence: at respectful polling rates this tool reliably
*sees* drops and tells you instantly, but it does not try to *be first* by
out-botting rival scripts. That trade-off is the point — see below.

## Honest race math

Rival bots poll every few seconds; the defaults here poll every 45–90s. At
those defaults you will usually not be first to a drop of 30–40 slots. What
this tool gives you: always-valid sessions (the hard part per the notes),
instant alerts, and a human booking in seconds. If the client's requirement
is strictly "be first, every time," that is a client conversation about
scope and risk, not a gap to fill quietly.

The one number that actually settles this debate — how long a slot stays
bookable after it drops — is unmeasured so far. `state/<account>/
slot_history.jsonl` (see Architecture above) starts measuring it from the
first live run; a week of data turns this from a guess into a fact.

## Local run

```bash
cd bls-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp config.example.yaml config.yaml   # then fill in after recon
python -m bls_bot check-config
python -m bls_bot run                # first run: settings.headless=false
```

Tests:

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -q
```

`tests/test_bls_site.py` drives real Chromium against a local fake portal
(`tests/conftest.py`), never the live site; those tests skip automatically
when Chromium is not installed. The HTML in `tests/fixtures/` is generic
placeholder markup except for the confirmed real no-slot text; swap in saved
copies of the real pages after the rest of recon.

## VPS

```bash
bash ops/vps-setup.sh
# fill config.yaml, then install ops/systemd/bls-bot.service (edit User=/WorkingDirectory=)
journalctl -u bls-bot -f
```

Any quality VPS close to the booking origin (Mumbai/Delhi region per the
earlier analysis) works; the monitor's advantage comes from alert latency
and warm sessions, not from hosting heroics.

## Learning references (conceptual)

- `rebrowser/rebrowser-patches` README — how automation leaks are detected
  and fixed at library level (the best free course on the topic).
- `daijro/camoufox` docs — how full device-identity browsers work.
- Test setups against `rebrowser-bot-detector`, browserscan.net,
  pixelscan.net to see which vectors leak.

These are for *understanding*. Wiring them into this bot is explicitly out
of scope — see "Scope line".

## Legal note

Automating the portal violates BLS's terms of service; accounts and IPs get
banned, and appointment-grabbing bots have drawn real legal attention in
several countries. The client should accept that accounts may be burned.
This tool is built to fail loud (alerts + backoff), never to fight the site.
