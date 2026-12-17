import pytest
from utils.elo import expected_score, update_elo, get_leaderboard


def test_expected_score_equal_ratings_is_half():
    assert expected_score(1200, 1200) == pytest.approx(0.5)


def test_expected_scores_sum_to_one():
    assert expected_score(1400, 1100) + expected_score(1100, 1400) == pytest.approx(1.0)


def test_higher_rated_player_is_favoured():
    assert expected_score(1500, 1000) > 0.9
    assert expected_score(1000, 1500) < 0.1


def test_equal_players_winner_gains_16_loser_loses_16():
    assert update_elo(1200, 1200, 1) == (1216, 1184)


def test_tie_between_equal_players_changes_nothing():
    assert update_elo(1200, 1200, 0.5) == (1200, 1200)


def test_total_rating_is_conserved_within_rounding():
    new_a, new_b = update_elo(1400, 1100, 0)
    assert abs((new_a + new_b) - 2500) <= 1


def test_upset_win_gains_more_than_expected_win():
    upset_gain = update_elo(1000, 1400, 1)[0] - 1000
    expected_gain = update_elo(1400, 1000, 1)[0] - 1400
    assert upset_gain > expected_gain > 0


def test_loser_never_gains_rating():
    new_a, new_b = update_elo(1300, 1250, 1)
    assert new_a > 1300
    assert new_b < 1250


def test_tie_moves_lower_rated_player_up():
    new_low, new_high = update_elo(1000, 1400, 0.5)
    assert new_low > 1000
    assert new_high < 1400


class FakeDB:
    def __init__(self, players):
        self._players = players

    def list_players(self):
        return self._players


def test_leaderboard_sorted_by_rating_desc():
    db = FakeDB([
        {"name": "a", "rating": 1000},
        {"name": "b", "rating": 1300},
        {"name": "c", "rating": 1100},
    ])
    assert [p["name"] for p in get_leaderboard(db)] == ["b", "c", "a"]


def test_leaderboard_missing_rating_defaults_to_1000():
    db = FakeDB([{"name": "new"}, {"name": "low", "rating": 900}, {"name": "high", "rating": 1100}])
    assert [p["name"] for p in get_leaderboard(db)] == ["high", "new", "low"]


def test_leaderboard_empty():
    assert get_leaderboard(FakeDB([])) == []
