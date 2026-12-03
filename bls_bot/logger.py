"""Logging setup: console (stdout) - systemd journald captures it on the VPS."""

from __future__ import annotations

import logging
import sys


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(name)-20s %(levelname)-7s %(message)s",
        stream=sys.stdout,
        force=True,
    )
