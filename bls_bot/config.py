"""Load and validate config.yaml.

Also produces a "recon report": every value still containing a TODO marker
is listed, so the skeleton tells you exactly what is missing before first
run. See RECON-CHECKLIST.md for how to fill each one in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

TODO_MARKER = "TODO"


class ConfigError(Exception):
    """config.yaml is missing, malformed, or incomplete."""


# Default page-text signatures used to classify a poll's outcome. All are
# matched case-insensitively as substrings of the page HTML. They are seeded
# from what other public BLS portals serve (see docs/REPOS.md); confirm and
# extend them against the real Mauritania pages during recon. Override any
# list in config.yaml under `signatures:`.
DEFAULT_SIGNATURES: dict[str, list[str]] = {
    # Hard bot block / "your account is flagged" / Cloudflare interstitial
    # -> stop hammering, alert. NB: "challenge-platform" is intentionally NOT
    # here - Cloudflare injects that script into ordinary pages too, so it
    # would match everything. "cf-chl" / "just a moment" are block-only.
    "blocked": [
        "unusual activity detected",
        "requires verification",
        "bls-sec-",
        "access denied",
        "you have been blocked",
        "are you a robot",
        "cf-chl",
        "just a moment",
        "attention required",
    ],
    # Explicit rate limiting -> back off, alert.
    "rate_limited": [
        "too many requests",
        "excessive requests",
    ],
    # Transient overload (common at drop time) -> short quiet retry, no alert.
    "overloaded": [
        "application temporarily unavailable",
        "temporarily unavailable",
        "service unavailable",
        "scheduled maintenance",
        "gateway time-out",
        "bad gateway",
    ],
    # CAPTCHA / number-grid: a human is needed. Never solved here. Bare
    # "captcha" is deliberately excluded (it matches normal widget/script
    # names); add the real signature after recon (RECON-CHECKLIST step 5).
    "needs_human": [
        "please select all boxes",
    ],
    # Page loaded but genuinely has no slots -> stay quiet (not an error).
    # "no slots available right now" is the confirmed real text on the
    # Mauritania portal's slot-selection page (manage-appointments), seen in
    # a live screenshot 2026-12-02. The rest are other BLS portals' wording,
    # kept as a fallback.
    "no_slots": [
        "no slots available right now",
        "no appointments available",
        "no slots are available",
        "currently, no slots",
    ],
}


@dataclass
class SiteCfg:
    base_url: str
    login_path: str
    check_url: str
    slot_selector: str
    date_attribute: str
    # Optional: a selector that is present ONLY when logged in (e.g. a Logout
    # link). When set it is the authoritative "session valid" signal, which is
    # more reliable than "no login form visible" on pages with decoy fields.
    logged_in_selector: str = ""


@dataclass
class AccountCfg:
    name: str
    email: str
    password: str


@dataclass
class SettingsCfg:
    min_interval_seconds: float = 45.0
    max_interval_seconds: float = 90.0
    backoff_initial_seconds: float = 120.0
    backoff_max_seconds: float = 1800.0
    # Short retry after a transient site overload (5xx / "temporarily
    # unavailable"). Kept well below backoff_initial so a drop is not missed
    # while the site is briefly struggling; no alert is sent for these.
    overloaded_retry_seconds: float = 30.0
    max_consecutive_challenges: int = 3
    heartbeat_hours: float = 6.0
    headless: bool = True
    log_level: str = "INFO"
    # Anti-detection options (see README "Bypassing Cloudflare bot detection"):
    # stealth: inject playwright-stealth patches to hide automation fingerprints
    stealth: bool = False
    # browser_channel: "" = bundled Chromium (default), "chrome" = real installed
    # Chrome, "msedge" = Edge. Real Chrome has genuine GPU/plugin fingerprints.
    browser_channel: str = ""


@dataclass
class BookingCfg:
    enabled: bool = False
    slot_preference: str = "Normal"  # "Normal" or "Premium"; empty = take first found
    confirm_selector: str = ""  # override the confirm button selector if default guesses fail


@dataclass
class TelegramCfg:
    bot_token: str = ""
    chat_id: str = ""
    # Optional second chat for low-urgency messages (startup, heartbeat,
    # backoff notices). Keeps the main chat for NEW SLOTS / blocked alerts
    # only. Falls back to chat_id when empty.
    status_chat_id: str = ""


@dataclass
class Config:
    site: SiteCfg
    accounts: list[AccountCfg]
    settings: SettingsCfg
    telegram: TelegramCfg
    booking: BookingCfg = field(default_factory=BookingCfg)
    signatures: dict[str, list[str]] = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_SIGNATURES.items()})
    raw: dict[str, Any] = field(repr=False, default_factory=dict)


def load_config(path: str | Path) -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(
            f"{p} not found - copy config.example.yaml to config.yaml and fill it in "
            "(see RECON-CHECKLIST.md for the recon steps each TODO value needs)"
        )
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {p}: {exc}")
    if not isinstance(raw, dict):
        raise ConfigError("config must be a YAML mapping")

    site_raw = raw.get("site") or {}
    for key in ("base_url", "login_path", "check_url", "slot_selector"):
        if not site_raw.get(key):
            raise ConfigError(f"site.{key} is missing")

    accounts_raw = raw.get("accounts") or []
    if not isinstance(accounts_raw, list) or not accounts_raw:
        raise ConfigError(
            "accounts: must be a non-empty list - each admin account gets its own session"
        )
    accounts: list[AccountCfg] = []
    for i, acc in enumerate(accounts_raw, 1):
        name = str(acc.get("name") or f"account{i}")
        email = acc.get("email")
        password = acc.get("password")
        if not email or not password:
            raise ConfigError(f"accounts[{i}] ('{name}'): email and password are required")
        accounts.append(AccountCfg(name=name, email=str(email), password=str(password)))
    names = [a.name for a in accounts]
    if len(names) != len(set(names)):
        raise ConfigError("account names must be unique (each gets its own state directory)")

    settings_raw = raw.get("settings") or {}
    try:
        settings = SettingsCfg(
            min_interval_seconds=float(settings_raw.get("min_interval_seconds", 45)),
            max_interval_seconds=float(settings_raw.get("max_interval_seconds", 90)),
            backoff_initial_seconds=float(settings_raw.get("backoff_initial_seconds", 120)),
            backoff_max_seconds=float(settings_raw.get("backoff_max_seconds", 1800)),
            overloaded_retry_seconds=float(settings_raw.get("overloaded_retry_seconds", 30)),
            max_consecutive_challenges=int(settings_raw.get("max_consecutive_challenges", 3)),
            heartbeat_hours=float(settings_raw.get("heartbeat_hours", 6)),
            headless=bool(settings_raw.get("headless", True)),
            log_level=str(settings_raw.get("log_level", "INFO")),
            stealth=bool(settings_raw.get("stealth", False)),
            browser_channel=str(settings_raw.get("browser_channel") or ""),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"settings: invalid value: {exc}")
    if settings.min_interval_seconds > settings.max_interval_seconds:
        raise ConfigError("settings.min_interval_seconds must be <= max_interval_seconds")
    if settings.heartbeat_hours < 0:
        raise ConfigError("settings.heartbeat_hours must be >= 0 (0 disables the heartbeat)")
    if settings.overloaded_retry_seconds < 0:
        raise ConfigError("settings.overloaded_retry_seconds must be >= 0")

    tg_raw = raw.get("telegram") or {}
    telegram = TelegramCfg(
        bot_token=str(tg_raw.get("bot_token") or ""),
        chat_id=str(tg_raw.get("chat_id") or ""),
        status_chat_id=str(tg_raw.get("status_chat_id") or ""),
    )

    site = SiteCfg(
        base_url=str(site_raw["base_url"]),
        login_path=str(site_raw["login_path"]),
        check_url=str(site_raw["check_url"]),
        slot_selector=str(site_raw["slot_selector"]),
        date_attribute=str(site_raw.get("date_attribute") or "data-date"),
        logged_in_selector=str(site_raw.get("logged_in_selector") or ""),
    )

    booking_raw = raw.get("booking") or {}
    booking = BookingCfg(
        enabled=bool(booking_raw.get("enabled", False)),
        slot_preference=str(booking_raw.get("slot_preference", "Normal")),
        confirm_selector=str(booking_raw.get("confirm_selector", "")),
    )

    signatures = {k: list(v) for k, v in DEFAULT_SIGNATURES.items()}
    sig_raw = raw.get("signatures") or {}
    if not isinstance(sig_raw, dict):
        raise ConfigError("signatures: must be a mapping of category -> list of strings")
    for key, val in sig_raw.items():
        if key not in DEFAULT_SIGNATURES:
            raise ConfigError(
                f"signatures.{key}: unknown category (expected one of {sorted(DEFAULT_SIGNATURES)})"
            )
        if not isinstance(val, list) or not all(isinstance(s, str) for s in val):
            raise ConfigError(f"signatures.{key}: must be a list of strings")
        new_sigs = [s for s in val if s.strip()]
        # Extend the defaults rather than replace them (ADD TO behaviour).
        for sig in new_sigs:
            if sig not in signatures[key]:
                signatures[key].append(sig)

    return Config(
        site=site, accounts=accounts, settings=settings, telegram=telegram,
        booking=booking, signatures=signatures, raw=raw,
    )


def recon_report(cfg: Config) -> list[str]:
    """Every config value still holding a TODO marker = recon not done yet."""
    issues: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str) and TODO_MARKER in node:
            issues.append(f"{path}: still contains TODO - {node!r}")

    walk(cfg.raw, "config")
    if not cfg.telegram.bot_token or not cfg.telegram.chat_id:
        issues.append("telegram: bot_token/chat_id missing - alerts will only be printed to the console")
    if cfg.settings.min_interval_seconds < 30:
        issues.append(
            f"settings.min_interval_seconds={cfg.settings.min_interval_seconds:g} is below the "
            "recommended floor of 30s (ban risk - see README 'Honest race math')"
        )
    return issues
