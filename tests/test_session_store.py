import json
import time

from bls_bot.session_store import SeenSlots, SlotHistory, storage_state_path


def test_diff_returns_only_new(tmp_path):
    store = SeenSlots(tmp_path / "seen.json")
    new = store.diff({"2026-12-05": ["08:50 AM"], "2026-12-06": ["09:20 AM"]})
    assert new == {"2026-12-05": ["08:50 AM"], "2026-12-06": ["09:20 AM"]}
    # same slots again -> nothing new (no alert spam)
    assert store.diff({"2026-12-05": ["08:50 AM"], "2026-12-06": ["09:20 AM"]}) == {}
    # one new slot among known ones -> only the new one
    new2 = store.diff({"2026-12-05": ["08:50 AM", "10:10 AM"]})
    assert new2 == {"2026-12-05": ["10:10 AM"]}


def test_state_persists_across_instances(tmp_path):
    p = tmp_path / "seen.json"
    SeenSlots(p).diff({"d1": ["s1"]})
    s2 = SeenSlots(p)
    assert s2.diff({"d1": ["s1"]}) == {}
    assert s2.diff({"d1": ["s2"]}) == {"d1": ["s2"]}


def test_corrupt_state_file_ignored(tmp_path):
    p = tmp_path / "seen.json"
    p.write_text("not json at all", encoding="utf-8")
    store = SeenSlots(p)
    assert store.diff({"d1": ["s1"]}) == {"d1": ["s1"]}


def test_storage_state_path_is_per_account(tmp_path):
    a = storage_state_path(tmp_path, "admin1")
    b = storage_state_path(tmp_path, "admin2")
    assert a != b
    assert a.parent.name == "admin1"


# --- SlotHistory: measures how long a slot stays bookable -----------------


def test_slot_history_writes_nothing_while_a_slot_is_still_alive(tmp_path):
    p = tmp_path / "hist.jsonl"
    h = SlotHistory(p)
    h.update({"2026-12-05": ["08:50 AM"]})
    h.update({"2026-12-05": ["08:50 AM"]})  # still there on the next poll
    assert not p.exists()


def test_slot_history_records_lifetime_once_the_slot_is_gone(tmp_path):
    p = tmp_path / "hist.jsonl"
    h = SlotHistory(p)
    h.update({"2026-12-05": ["08:50 AM"]})
    time.sleep(0.02)
    h.update({})  # no longer present
    assert p.exists()
    lines = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["slot"] == "2026-12-05|08:50 AM"
    assert lines[0]["lifetime_seconds"] >= 0
    assert lines[0]["last_seen"] >= lines[0]["first_seen"]


def test_slot_history_only_logs_the_slot_that_actually_disappeared(tmp_path):
    p = tmp_path / "hist.jsonl"
    h = SlotHistory(p)
    h.update({"d1": ["s1"], "d2": ["s2"]})
    h.update({"d1": ["s1"]})  # d2 gone, d1 still there
    lines = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["slot"] == "d2|s2"


def test_slot_history_keeps_first_seen_across_restarts(tmp_path):
    """A restart must not reset the clock on a slot that is still alive."""
    p = tmp_path / "hist.jsonl"
    SlotHistory(p).update({"d1": ["s1"]})
    h2 = SlotHistory(p)  # a fresh instance, as after a process restart
    h2.update({"d1": ["s1"]})  # still alive -> no line written
    assert not p.exists()
    h2.update({})  # now gone
    assert p.exists()
    assert len(p.read_text(encoding="utf-8").splitlines()) == 1
