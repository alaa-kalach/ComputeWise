from decimal import Decimal as D

from app.budget.ledger import Totals, key_share


def test_below_80_percent_keys_keep_the_old_rule():
    assert key_share(Totals(D("100"), D("79")), 3) is None


def test_three_keys_at_85_percent_get_a_third_each():
    assert key_share(Totals(D("100"), D("85")), 3) == D("5")


def test_it_starts_at_exactly_80_percent():
    assert key_share(Totals(D("100"), D("80")), 2) == D("10")


def test_shares_are_rounded_down_so_they_never_exceed_what_is_left():
    share = key_share(Totals(D("100"), D("90")), 3)
    assert share == D("3.3333")
    assert share * 3 <= D("10")


def test_one_key_gets_everything_that_is_left():
    assert key_share(Totals(D("100"), D("85")), 1) == D("15")


def test_a_used_up_team_leaves_nothing_for_any_key():
    assert key_share(Totals(D("100"), D("100")), 3) == D("0")
    assert key_share(Totals(D("100"), D("120")), 3) == D("0")


def test_no_live_keys_means_no_share():
    assert key_share(Totals(D("100"), D("85")), 0) is None
