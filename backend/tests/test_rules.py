from fpl_solver import rules


def test_squad_quota_sums_to_fifteen():
    assert sum(rules.SQUAD_QUOTA.values()) == 15


def test_xi_bounds_allow_eleven():
    assert sum(rules.XI_MIN.values()) <= 11 <= sum(rules.XI_MAX.values())
    assert rules.XI_MIN["GK"] == rules.XI_MAX["GK"] == 1
