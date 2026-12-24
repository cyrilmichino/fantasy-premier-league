from fpl_solver.sources.matching import ExternalRow, match_players, normalise, team_aliases
from tests.factories import make_bootstrap, make_player


def test_accents_match():
    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Gyökeres", full_name="Viktor Gyökeres", team_short="ARS"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Gyokeres", team="ARS", position="FWD")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {0: 1}
    assert unmatched == []


def test_same_name_split_by_team():
    players = {
        1: make_player(
            1, "DEF", team_id=1, web_name="Gabriel", full_name="Gabriel Magalhaes", team_short="ARS"
        ),
        2: make_player(
            2, "DEF", team_id=2, web_name="Gabriel", full_name="Gabriel Jesus", team_short="CHE"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Gabriel", team="ARS", position="DEF")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {0: 1}
    assert unmatched == []


def test_ambiguous_within_team_unmatched():
    players = {
        1: make_player(
            1, "DEF", team_id=1, web_name="Gabriel", full_name="Gabriel Magalhaes", team_short="ARS"
        ),
        2: make_player(
            2,
            "DEF",
            team_id=1,
            web_name="Gabriel",
            full_name="Gabriel dos Santos",
            team_short="ARS",
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Gabriel", team="ARS", position="DEF")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {}
    assert unmatched == rows


def test_player_never_claimed_twice():
    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Haaland", full_name="Erling Haaland", team_short="MCI"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [
        ExternalRow(name="Haaland", team="MCI", position="FWD"),
        ExternalRow(name="Haaland", team="MCI", position="FWD"),
    ]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {0: 1}
    assert unmatched == [rows[1]]


def test_unknown_team_unmatched():
    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Haaland", full_name="Erling Haaland", team_short="MCI"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Haaland", team="Unknown FC", position="FWD")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {}
    assert unmatched == rows


def test_normalise_strips_accents_lowercases_and_collapses_non_alphanumerics():
    assert normalise("Gyökeres") == "gyokeres"
    assert normalise("Saint-Maximin, J.") == "saint maximin j"


def test_team_aliases_maps_normalised_name_and_short_name():
    players = {1: make_player(1, "FWD", team_id=1, team_short="MCI")}
    bootstrap = make_bootstrap(players)
    bootstrap["teams"][0]["name"] = "Man City"

    aliases = team_aliases(bootstrap)

    assert aliases["man city"] == 1
    assert aliases["mci"] == 1


def test_containment_tier_matches_unique_substring_candidate():
    players = {
        1: make_player(
            1,
            "MID",
            team_id=1,
            web_name="K. De Bruyne",
            full_name="Kevin De Bruyne",
            team_short="MCI",
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="De Bruyne", team="MCI", position="MID")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {0: 1}
    assert unmatched == []


def test_containment_tier_does_not_match_raw_substring():
    players = {
        1: make_player(
            1,
            "DEF",
            team_id=1,
            web_name="Maehle",
            full_name="Joakim Maehle",
            team_short="ARS",
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Kim", team="ARS", position="DEF")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {}
    assert unmatched == rows


def test_containment_tier_still_matches_whole_word_subset():
    players = {
        1: make_player(
            1,
            "DEF",
            team_id=1,
            web_name="Gabriel",
            full_name="Gabriel dos Santos Magalhaes",
            team_short="ARS",
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Gabriel", team="ARS", position="DEF")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {0: 1}
    assert unmatched == []


def test_blank_name_unmatched():
    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Haaland", full_name="Erling Haaland", team_short="MCI"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="---", team="MCI", position="FWD")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {}
    assert unmatched == rows


def test_close_match_ambiguous_when_full_names_collide():
    players = {
        1: make_player(
            1, "MID", team_id=1, web_name="J. Silva", full_name="Joao Silva", team_short="MCI"
        ),
        2: make_player(
            2, "MID", team_id=1, web_name="J2. Silva", full_name="Joao Silva", team_short="MCI"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    # Close to "Joao Silva" (ratio 0.95 > the 0.85 cutoff) but not an exact or
    # containment match against either candidate, so this only resolves via tier 3.
    rows = [ExternalRow(name="Joa Silva", team="MCI", position="MID")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {}
    assert unmatched == rows


def test_normalise_transliterates_non_decomposing_letters():
    assert normalise("Ødegaard") == "odegaard"
    assert normalise("Æsir Bjørn") == "aesir bjorn"


def test_accents_match_non_decomposing_letter():
    players = {
        1: make_player(
            1, "MID", team_id=1, web_name="Ødegaard", full_name="Martin Ødegaard", team_short="ARS"
        ),
    }
    aliases = team_aliases(make_bootstrap(players))
    rows = [ExternalRow(name="Odegaard", team="ARS", position="MID")]

    matches, unmatched = match_players(rows, players, aliases)

    assert matches == {0: 1}
    assert unmatched == []
