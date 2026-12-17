"""Tests for the match-state logic in utils/db.py, using an in-memory fake
of firebase_admin.db so nothing touches the real database."""
import copy

import pytest

from utils import db as dbmod


class FakeRef:
    def __init__(self, root, path):
        self.root = root
        self.path = [p for p in path.split("/") if p]

    def _parent(self, create=False):
        node = self.root
        for key in self.path[:-1]:
            if key not in node or not isinstance(node[key], dict):
                if not create:
                    return None
                node[key] = {}
            node = node[key]
        return node

    def get(self):
        node = self.root
        for key in self.path:
            if not isinstance(node, dict) or key not in node:
                return None
            node = node[key]
        return copy.deepcopy(node)

    def set(self, value):
        self._parent(create=True)[self.path[-1]] = copy.deepcopy(value)

    def delete(self):
        parent = self._parent()
        if parent is not None:
            parent.pop(self.path[-1], None)

    def child(self, sub):
        return FakeRef(self.root, "/".join(self.path + [sub]))

    def transaction(self, fn):
        new = fn(self.get())
        self.set(new)
        return new


class FakeFirebase:
    def __init__(self, data=None):
        self.data = data or {}

    def reference(self, path):
        return FakeRef(self.data, path)


@pytest.fixture
def fb(monkeypatch):
    fake = FakeFirebase()
    monkeypatch.setattr(dbmod, "db", fake)
    monkeypatch.setattr(dbmod, "init_db", lambda: None)
    return fake


# ---------- round keys / accessors ----------

def test_round_key_is_letter_prefixed():
    assert dbmod._round_key(1) == "r1"
    assert dbmod._round_key(5) == "r5"


def test_get_round_defaults_to_current_round():
    state = {"round_number": 2, "rounds": {"r1": {"puzzle": "a"}, "r2": {"puzzle": "b"}}}
    assert dbmod.get_round(state)["puzzle"] == "b"


def test_get_round_explicit_round():
    state = {"round_number": 2, "rounds": {"r1": {"puzzle": "a"}, "r2": {"puzzle": "b"}}}
    assert dbmod.get_round(state, 1)["puzzle"] == "a"


def test_get_round_missing_returns_empty_round():
    r = dbmod.get_round({"round_number": 3, "rounds": {"r1": {}}})
    assert r == {"puzzle": None, "submissions": {}, "test_results": {}, "verdict": None}


def test_get_round_handles_no_rounds_key():
    assert dbmod.get_round({})["puzzle"] is None


# ---------- both_submitted ----------

def test_both_submitted_true_when_every_player_submitted():
    rs = {"submissions": {"a": {}, "b": {}}}
    assert dbmod.both_submitted(rs, {"a": {}, "b": {}}) is True


def test_both_submitted_false_with_one_submission():
    assert dbmod.both_submitted({"submissions": {"a": {}}}, {"a": {}, "b": {}}) is False


def test_both_submitted_false_when_names_do_not_match_players():
    assert dbmod.both_submitted({"submissions": {"a": {}, "x": {}}}, {"a": {}, "b": {}}) is False


def test_both_submitted_false_with_no_submissions():
    assert dbmod.both_submitted({}, {"a": {}, "b": {}}) is False
    assert dbmod.both_submitted({"submissions": None}, {"a": {}, "b": {}}) is False


# ---------- stale-claim detection ----------

def test_missing_timestamp_is_stale():
    assert dbmod._claim_is_stale(None) is True


def test_fresh_claim_is_not_stale(monkeypatch):
    monkeypatch.setattr(dbmod, "_now_ms", lambda: 100_000)
    assert dbmod._claim_is_stale(95_000, 20) is False


def test_old_claim_is_stale(monkeypatch):
    monkeypatch.setattr(dbmod, "_now_ms", lambda: 100_000)
    assert dbmod._claim_is_stale(70_000, 20) is True


def test_puzzle_claim_uses_longer_180s_window(monkeypatch):
    monkeypatch.setattr(dbmod, "_now_ms", lambda: 1_000_000)
    assert dbmod.claim_is_stale({"puzzle_generation_claimed_at": 1_000_000 - 100_000}) is False
    assert dbmod.claim_is_stale({"puzzle_generation_claimed_at": 1_000_000 - 200_000}) is True


def test_judging_claim_staleness(monkeypatch):
    monkeypatch.setattr(dbmod, "_now_ms", lambda: 100_000)
    assert dbmod.judging_claim_is_stale({"judging_claimed_at": 99_000}) is False
    assert dbmod.judging_claim_is_stale({}) is True


# ---------- claim guard: exactly one session wins ----------

def test_first_claimer_wins_second_loses(fb):
    assert dbmod.try_claim_judging("m1", 1, "alice") is True
    assert dbmod.try_claim_judging("m1", 1, "bob") is False
    claimed = fb.data["matches"]["m1"]["rounds"]["r1"]
    assert claimed["judging_claimed_by"] == "alice"
    assert "judging_claimed_at" in claimed


def test_claims_are_per_round(fb):
    assert dbmod.try_claim_judging("m1", 1, "alice") is True
    assert dbmod.try_claim_judging("m1", 2, "bob") is True


# ---------- round verdict ----------

def seed_match(fb, **overrides):
    match = {"round_number": 1, "rounds_total": 3, "status": "active",
             "round_wins": {"a": 0, "b": 0}, "rounds": {"r1": {}}}
    match.update(overrides)
    fb.data["matches"] = {"m1": match}


def test_verdict_increments_winner_only(fb):
    seed_match(fb)
    dbmod.record_round_verdict("m1", 1, {"winner": "a"}, "a")
    m = fb.data["matches"]["m1"]
    assert m["round_wins"] == {"a": 1, "b": 0}
    assert m["rounds"]["r1"]["verdict"] == {"winner": "a"}


def test_tied_round_changes_no_scores(fb):
    seed_match(fb)
    dbmod.record_round_verdict("m1", 1, {"winner": None}, None)
    assert fb.data["matches"]["m1"]["round_wins"] == {"a": 0, "b": 0}


def test_verdict_does_not_advance_round_or_status(fb):
    seed_match(fb)
    dbmod.record_round_verdict("m1", 1, {}, "a")
    m = fb.data["matches"]["m1"]
    assert m["round_number"] == 1
    assert m["status"] == "active"


def test_winner_accumulates_across_rounds(fb):
    seed_match(fb)
    dbmod.record_round_verdict("m1", 1, {}, "a")
    dbmod.record_round_verdict("m1", 2, {}, "a")
    assert fb.data["matches"]["m1"]["round_wins"]["a"] == 2


# ---------- advance_round ----------

def test_advance_moves_to_next_round(fb):
    seed_match(fb)
    assert dbmod.advance_round("m1", 1) is True
    m = fb.data["matches"]["m1"]
    assert m["round_number"] == 2
    assert m["status"] == "waiting_next_round"


def test_advance_after_last_round_ends_match(fb):
    seed_match(fb, round_number=3)
    assert dbmod.advance_round("m1", 3) is True
    assert fb.data["matches"]["m1"]["status"] == "match_over"


def test_double_click_continue_is_a_noop(fb):
    """Both tabs click CONTINUE for round 1: only one advance happens."""
    seed_match(fb)
    assert dbmod.advance_round("m1", 1) is True
    assert dbmod.advance_round("m1", 1) is False
    assert fb.data["matches"]["m1"]["round_number"] == 2


def test_single_round_match_goes_straight_to_match_over(fb):
    seed_match(fb, rounds_total=1)
    dbmod.advance_round("m1", 1)
    assert fb.data["matches"]["m1"]["status"] == "match_over"
