# Recon checklist — do this before filling any TODO in config.yaml

One focused DevTools hour with a **test account** replaces days of guessing.
Do it on your own machine first, not the VPS. Get 2–3 real accounts from
Mohamed before promising anything: per the meeting notes, login is the
hardest step and the site rate-limits, so nothing is quotable until the flow
below is verified against the live portal.

## 0. Preparation

- Log in by hand once, the way an admin normally would. Keep the site tab
  open with DevTools → Network tab recording from the start.
- Expect instability: the notes say at drop time even manual login hangs and
  needs several attempts. Don't confuse that with a bug in your setup.

## 1. Login flow (feeds `site.login_path`, and selectors in `bls_site.py`)

- [ ] Exact login URL and the form's field names (`input[name=...]`)
- [ ] Submit button selector
- [ ] Wrong-password behaviour (error text? lockout countdown?)
- [ ] Any email/SMS verification on login
- [ ] Where the browser lands right after login (this is your base for step 2)

## 2. The booking path (feeds `site.check_url`)

The notes describe: `login → Book → Manage → appointments page`, where the
appointments page **only renders when slots exist**.

- [x] **CONFIRMED 2026-12-02** URL of the slot-selection page:
      `https://spain-mauritania.blsinternational.com/manage-appointments`,
      reached via Manage → an existing appointment's "More actions" →
      "Continue to slot selection". The account needs an appointment
      application already created (Book → fill the form) for this to show
      the calendar instead of something else — confirm this holds for every
      account you add.
- [x] **CONFIRMED** What the site shows with **no** slots: "No slots
      available right now" / "We've saved your appointment details. New
      slots are added regularly. Check back later to book." (already the
      default `no_slots` signature in `config.py`)
- [ ] Whether the calendar appears for the Nouakchott centre only (notes:
      Nouakchott only, not Nouadhibou)
- [ ] The exact login page path (a screenshot showed a plain Email+Password
      form, but the path itself was cut off — confirm via
      `bootstrap_session.py`, checking the browser's address bar)

## 3. Slot markup (feeds `site.slot_selector`, `site.date_attribute`)

A 2026-12-02 screenshot shows pill-shaped time buttons (e.g. `8:50 AM`)
grouped under "Normal"/"Premium" headers, one pre-selectable with a
checkmark, next to a calendar day-picker colour/legend-coded by
availability level (High/Limited/Almost full/Not available) — a day being
clickable is not the same as a time slot being available. Still needed from
the real DOM:

- [ ] Tag + classes of an available day and a time slot (e.g. `8:50 AM`,
      Premium vs Normal per the notes)
- [ ] Any attribute holding the date (`data-date`, `id="2026-12-05"`, ...)
- [ ] A CSS selector that matches **available** slots only (not greyed days)
- [ ] Paste a small DOM snippet into the report — it makes selector writing trivial
- [ ] A stable element that's visible **only when logged in** (e.g. a
      "Logout" link or the account menu) — feeds `site.logged_in_selector`,
      a more reliable session check than "no login form visible"

## 4. Network traffic (may replace the HTML scraping entirely)

Run `python scripts/capture_traffic.py` while doing this step — it records
every XHR/fetch response and prints the likely slot-data endpoints for you.

- [ ] Does slot data arrive via an XHR/fetch call returning JSON?
- [ ] If yes: record the URL, method, and whether it needs only cookies
      (no special headers). Then `fetch_availability()` in `bls_site.py`
      can swap `page.goto` for `self._context.request.get(url)` and parse
      JSON — lighter, faster, and it skips rendering the whole page.

## 5. Protections (feeds `signatures:` in `config.yaml`, and the client talk)

- [ ] **The single most important finding left:** does a captcha / number-grid
      appear on the **slot-selection page itself** (not just at login), and
      how often — every time, sometimes, or never once logged in? If it
      shows up often, unattended polling can't work within this project's
      scope and the design needs to switch to a human-in-the-loop mode
      (`docs/PROJECT.md` §7/§9, decision Q6) — this changes task 5 in
      `CLAUDE_PROMPT.md`.
- [ ] Any captcha on login: which one (reCAPTCHA / Turnstile / hCaptcha /
      custom)? A 2026-12-02 screenshot showed none visible on a first visit —
      confirm it stays that way after a few login attempts.
- [ ] Any visible rate limit or "please wait" behaviour, and its exact text
- [ ] What an anti-bot block looks like (page text/artifacts). One real
      example is already confirmed and wired in: a plain anonymous request
      to the site got a Cloudflare 403 reading "Unusual activity detected -
      We noticed something unusual on your account. Status: Requires
      verification. Reference: BLS-SEC-014" — note whether a *logged-in*
      block looks the same or different.
- [ ] Note: this repo does **not** integrate a solver (see `captcha.py`);
      document what you see so the client conversation happens with facts.

## 6. Booking-click flow (documentation only — for the scoping conversation)

The notes say booking is one click on the slot, with no client data filled
in. Record **only as documentation**: how many clicks from calendar to
confirmation, whether a captcha appears at booking time, and what
confirmation looks like. This repo stops before that click (`booker.py` is
an intentional stub); the documentation exists so the client decision about
automating it can be made openly and priced with the account-burn risk.

## 7. Send back

A short report with: the 3 URLs, the DOM snippets, the captcha answer, and
screenshots of the calendar-with-slots and the Manage page. With that,
`config.yaml` gets filled in and the first real run happens the same day.
