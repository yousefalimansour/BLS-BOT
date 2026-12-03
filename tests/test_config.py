import textwrap

import pytest

from bls_bot.config import DEFAULT_SIGNATURES, ConfigError, load_config, recon_report

VALID = """\
    site:
      base_url: "https://spain-mauritania.blsinternational.com"
      login_path: "/login"
      check_url: "https://spain-mauritania.blsinternational.com/appointments"
      slot_selector: ".slot-available"
      date_attribute: "data-date"
    accounts:
      - name: admin1
        email: a1@example.com
        password: secret1
      - name: admin2
        email: a2@example.com
        password: secret2
    telegram:
      bot_token: "123456:abc"
      chat_id: "42"
    settings:
      min_interval_seconds: 45
      max_interval_seconds: 90
"""


def write_config(tmp_path, text):
    p = tmp_path / "config.yaml"
    p.write_text(textwrap.dedent(text), encoding="utf-8")
    return str(p)


def test_valid_config_loads(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert [a.name for a in cfg.accounts] == ["admin1", "admin2"]
    assert cfg.settings.min_interval_seconds == 45.0
    assert cfg.settings.max_interval_seconds == 90.0
    assert cfg.site.slot_selector == ".slot-available"
    assert cfg.site.date_attribute == "data-date"


def test_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.yaml")


def test_missing_accounts_rejected(tmp_path):
    text = "site:\n  base_url: x\n  login_path: y\n  check_url: z\n  slot_selector: s\naccounts: []\n"
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, text))


def test_missing_account_password_rejected(tmp_path):
    text = VALID.replace("password: secret2\n", "")
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, text))


def test_duplicate_account_names_rejected(tmp_path):
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, VALID.replace("admin2", "admin1")))


def test_interval_order_validated(tmp_path):
    bad = VALID.replace("min_interval_seconds: 45", "min_interval_seconds: 120")
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, bad))


def test_non_numeric_setting_rejected(tmp_path):
    bad = VALID.replace("min_interval_seconds: 45", "min_interval_seconds: fast")
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, bad))


def test_recon_report_flags_todos(tmp_path):
    recon = VALID.replace('"/login"', '"/TODO-login-url"')
    recon = recon.replace("secret1", "TODO")
    cfg = load_config(write_config(tmp_path, recon))
    issues = recon_report(cfg)
    assert any("site.login_path" in i for i in issues)
    assert any("accounts" in i for i in issues)


def test_recon_report_flags_low_interval(tmp_path):
    recon = VALID.replace("min_interval_seconds: 45", "min_interval_seconds: 5")
    cfg = load_config(write_config(tmp_path, recon))
    assert any("min_interval_seconds" in i for i in recon_report(cfg))


def test_recon_report_clean_for_valid(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert recon_report(cfg) == []


def test_heartbeat_defaults_on(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert cfg.settings.heartbeat_hours == 6.0


def test_heartbeat_negative_rejected(tmp_path):
    bad = VALID.replace(
        "min_interval_seconds: 45",
        "heartbeat_hours: -1\n      min_interval_seconds: 45",
    )
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, bad))


def test_overloaded_retry_seconds_default(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert cfg.settings.overloaded_retry_seconds == 30.0


def test_overloaded_retry_seconds_negative_rejected(tmp_path):
    bad = VALID.replace(
        "min_interval_seconds: 45",
        "overloaded_retry_seconds: -1\n      min_interval_seconds: 45",
    )
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, bad))


def test_status_chat_id_defaults_empty(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert cfg.telegram.status_chat_id == ""


def test_status_chat_id_parsed(tmp_path):
    with_status = VALID.replace(
        'chat_id: "42"', 'chat_id: "42"\n      status_chat_id: "99"'
    )
    cfg = load_config(write_config(tmp_path, with_status))
    assert cfg.telegram.status_chat_id == "99"


def test_logged_in_selector_defaults_empty(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert cfg.site.logged_in_selector == ""


def test_logged_in_selector_parsed(tmp_path):
    with_marker = VALID.replace(
        'date_attribute: "data-date"',
        'date_attribute: "data-date"\n      logged_in_selector: "text=Logout"',
    )
    cfg = load_config(write_config(tmp_path, with_marker))
    assert cfg.site.logged_in_selector == "text=Logout"


def test_signatures_default_to_builtins(tmp_path):
    cfg = load_config(write_config(tmp_path, VALID))
    assert cfg.signatures == DEFAULT_SIGNATURES
    # must be a real copy, not a shared reference the caller could mutate
    cfg.signatures["blocked"].append("mutated")
    assert "mutated" not in DEFAULT_SIGNATURES["blocked"]


def test_signatures_override_replaces_one_category(tmp_path):
    # VALID is dedented first: appending flush-left YAML, then letting
    # write_config() dedent again, would no-op and leave VALID mis-indented.
    text = textwrap.dedent(VALID) + '\nsignatures:\n  needs_human:\n    - "custom captcha text"\n'
    cfg = load_config(write_config(tmp_path, text))
    assert cfg.signatures["needs_human"] == ["custom captcha text"]
    assert cfg.signatures["blocked"] == DEFAULT_SIGNATURES["blocked"]  # other categories untouched


def test_signatures_unknown_category_rejected(tmp_path):
    text = textwrap.dedent(VALID) + '\nsignatures:\n  not_a_real_category:\n    - "x"\n'
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, text))


def test_signatures_non_list_value_rejected(tmp_path):
    text = textwrap.dedent(VALID) + '\nsignatures:\n  blocked: "not a list"\n'
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, text))
