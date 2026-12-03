"""Command line entry: run | check-config | accounts."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .config import Config, ConfigError, load_config, recon_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bls-bot",
        description="Multi-account BLS slot monitor (alert-only skeleton).",
    )
    parser.add_argument(
        "command",
        choices=["run", "check-config", "accounts"],
        help="run=monitor 24/7; check-config=validate + recon report; accounts=list accounts",
    )
    parser.add_argument(
        "--config", default="config.yaml", help="path to config.yaml (default: ./config.yaml)"
    )
    parser.add_argument(
        "--state-dir", default="state", help="directory for sessions + seen slots (default: ./state)"
    )
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.command == "check-config":
        return _check_config(cfg)
    if args.command == "accounts":
        return _accounts(cfg, Path(args.state_dir))

    # run (deferred import so check-config/accounts work without playwright installed)
    from .logger import setup_logging
    from .orchestrator import run

    setup_logging(cfg.settings.log_level)
    try:
        asyncio.run(run(cfg, Path(args.state_dir)))
    except KeyboardInterrupt:
        pass
    return 0


def _check_config(cfg: Config) -> int:
    print(f"site       : {cfg.site.base_url} (login: {cfg.site.login_path})")
    print(f"check page : {cfg.site.check_url}")
    print(f"slots      : selector={cfg.site.slot_selector!r} date_attr={cfg.site.date_attribute!r}")
    print(f"accounts   : {', '.join(a.name for a in cfg.accounts)}")
    print(
        f"polling    : {cfg.settings.min_interval_seconds:g}-"
        f"{cfg.settings.max_interval_seconds:g}s jittered, "
        f"backoff {cfg.settings.backoff_initial_seconds:g}->{cfg.settings.backoff_max_seconds:g}s"
    )
    issues = recon_report(cfg)
    if issues:
        print("\nrecon / setup still needed:")
        for issue in issues:
            print(f"  ! {issue}")
        return 1
    print(
        "\nconfig is complete - selectors still need verifying against the live site "
        "(RECON-CHECKLIST.md step 3)."
    )
    return 0


def _accounts(cfg: Config, state_root: Path) -> int:
    print(f"{len(cfg.accounts)} account(s):")
    for acc in cfg.accounts:
        st = state_root / acc.name / "storage_state.json"
        print(f"  - {acc.name} <{acc.email}>  session: {'saved' if st.exists() else 'none yet'}")
    return 0
