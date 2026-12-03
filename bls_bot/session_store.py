"""Per-account persistent state: Playwright storage_state + seen-slot memory."""

from __future__ import annotations

import json
import time
from pathlib import Path


def account_state_dir(state_root: Path, account_name: str) -> Path:
    d = Path(state_root) / account_name
    d.mkdir(parents=True, exist_ok=True)
    return d


def storage_state_path(state_root: Path, account_name: str) -> Path:
    return account_state_dir(state_root, account_name) / "storage_state.json"


class SeenSlots:
    """Remembers (date|slot) pairs already alerted so restarts do not re-alert."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.seen: set[str] = set()
        if self.path.exists():
            try:
                self.seen = set(json.loads(self.path.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                self.seen = set()

    def diff(self, slots: dict[str, list[str]]) -> dict[str, list[str]]:
        """Return only (date, labels) never seen before; remember everything seen."""
        new: dict[str, list[str]] = {}
        for date, labels in slots.items():
            fresh = [label for label in labels if f"{date}|{label}" not in self.seen]
            if fresh:
                new[date] = fresh
        for date, labels in slots.items():
            for label in labels:
                self.seen.add(f"{date}|{label}")
        if new:
            self.save()
        return new

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(sorted(self.seen)), encoding="utf-8")


class SlotHistory:
    """Measures how long each slot stays bookable after it appears.

    This is the number that decides whether a human reacting to a Telegram
    alert can realistically book in time, or whether nothing short of
    automated clicking would ever make it (see docs/PROJECT.md "Honest race
    math"). It does not change any alerting behaviour - it is a read-only
    log for later analysis.

    One line is appended to a JSONL file each time a previously-seen slot is
    no longer present on a poll. `lifetime_seconds` is an approximation: the
    slot disappeared sometime between the previous poll and this one, so the
    true lifetime is between (this gap) less than, and up to one poll
    interval more than, the reported value. A restart after downtime can
    inflate one reading for slots that vanished while the process was down.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._state_path = self.path.with_suffix(".state.json")
        self._alive: dict[str, float] = {}
        if self._state_path.exists():
            try:
                self._alive = json.loads(self._state_path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                self._alive = {}

    def update(self, slots: dict[str, list[str]]) -> None:
        """Call once per successful poll with the slots currently showing.

        Do NOT call this with a guess when a poll failed (e.g. a dead
        session) - that would record every slot as having just vanished.
        """
        now = time.time()
        current = {f"{date}|{label}" for date, labels in slots.items() for label in labels}

        for key in current:
            self._alive.setdefault(key, now)

        gone = [key for key in self._alive if key not in current]
        if gone:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                for key in gone:
                    first_seen = self._alive.pop(key)
                    f.write(
                        json.dumps(
                            {
                                "slot": key,
                                "first_seen": first_seen,
                                "last_seen": now,
                                "lifetime_seconds": round(now - first_seen, 1),
                            }
                        )
                        + "\n"
                    )

        if gone or current:
            self._save_state()

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(self._alive), encoding="utf-8")
