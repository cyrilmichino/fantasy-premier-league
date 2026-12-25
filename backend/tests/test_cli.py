import os

import httpx
import pytest

from fpl_solver import cli
from fpl_solver.cli import main
from fpl_solver.fpl_api import FplClient
from tests.factories import make_bootstrap, make_entry_responses, make_pool

BASE_URL = "https://example.com/api/"


def _squad_ids(pool):
    """A legal 15: GKs from clubs 1-2, DEF/MID from 1-5, FWDs from 3-5 (3 per club)."""
    wanted = {"GK": (1, 2), "DEF": (1, 2, 3, 4, 5), "MID": (1, 2, 3, 4, 5), "FWD": (3, 4, 5)}
    return [
        next(p.id for p in pool.values() if p.position == pos and p.team_id == team)
        for pos, teams in wanted.items()
        for team in teams
    ]


def _client(
    pool,
    *,
    team_id: int = 1,
    bank: int = 13,
    unknown_team: bool = False,
    override: tuple[str, httpx.Response] | None = None,
) -> FplClient:
    """`override` is a (path, response) pair answered instead of the normal handler."""
    bootstrap = make_bootstrap(pool, gw_next=10)
    entry_handler = make_entry_responses(
        team_id, picks={9: _squad_ids(pool)}, bank={9: bank}, started_event=1
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if override and request.url.path == override[0]:
            return override[1]
        if request.url.path == "/api/bootstrap-static/":
            return httpx.Response(200, json=bootstrap)
        if unknown_team:
            return httpx.Response(404)
        return entry_handler(request)

    return FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)


def _dead_http() -> httpx.Client:
    """A third-party HTTP client that 404s everything - `--source fpl_official`
    never calls it, so tests using it make no real network use."""
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))


def test_cli_prints_roll_and_recommendation(capsys):
    pool = make_pool()
    client = _client(pool)

    exit_code = main(
        ["plan", "--team-id", "1", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "1"],
        client=client,
        http=_dead_http(),
    )

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "ROLL" in out
    assert "Recommendation:" in out


def test_cli_unknown_team_exit_2(capsys):
    pool = make_pool()
    client = _client(pool, unknown_team=True)

    exit_code = main(
        ["plan", "--team-id", "999", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "1"],
        client=client,
        http=_dead_http(),
    )

    assert exit_code == 2
    assert "No team 999 exists this season" in capsys.readouterr().err


def test_cli_season_finished_exit_2(capsys):
    """No event has `is_next` set (gw_next out of range) -> `next_gameweek` raises
    ValueError("season finished"), which must map to exit 2 like the other ValueErrors."""
    pool = make_pool()
    bootstrap = make_bootstrap(pool, gw_next=39)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/bootstrap-static/":
            return httpx.Response(200, json=bootstrap)
        raise AssertionError(f"unexpected path requested: {request.url.path}")

    client = FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)

    exit_code = main(
        ["plan", "--team-id", "1", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "1"],
        client=client,
        http=_dead_http(),
    )

    assert exit_code == 2
    assert "season finished" in capsys.readouterr().err


def test_cli_infeasible_exit_4(capsys):
    pool = make_pool()
    client = _client(pool)

    exit_code = main(
        ["plan", "--team-id", "1", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "5"],
        client=client,
        http=_dead_http(),
    )

    assert exit_code == 4
    assert "covers GW10 only; try --horizon 1" in capsys.readouterr().err


def test_cli_bank_override(capsys):
    pool = make_pool()
    client = _client(pool)

    exit_code = main(
        [
            "plan", "--team-id", "1", "--free-transfers", "2",
            "--source", "fpl_official", "--horizon", "1", "--bank", "9.9",
        ],
        client=client,
        http=_dead_http(),
    )

    assert exit_code == 0
    assert "Bank £9.9m" in capsys.readouterr().out


def test_cli_free_transfers_required_and_bounded(capsys):
    with pytest.raises(SystemExit) as missing:
        main(["plan", "--team-id", "1", "--source", "fpl_official", "--horizon", "1"])
    assert missing.value.code == 2

    with pytest.raises(SystemExit) as out_of_range:
        main(
            ["plan", "--team-id", "1", "--free-transfers", "6", "--source", "fpl_official", "--horizon", "1"]
        )
    assert out_of_range.value.code == 2


@pytest.mark.parametrize(
    ("path", "response"),
    [
        ("/api/bootstrap-static/", httpx.Response(403)),
        ("/api/entry/1/", httpx.Response(200, text="<html>blocked</html>")),
    ],
)
def test_cli_unexpected_fpl_response_exit_3(capsys, path, response):
    client = _client(make_pool(), override=(path, response))

    exit_code = main(
        ["plan", "--team-id", "1", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "1"],
        client=client,
        http=_dead_http(),
    )

    assert exit_code == 3
    assert "FPL returned an unexpected response" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad", [["--horizon", "7"], ["--max-hits", "-1"], ["--decay", "0"], ["--min-gain", "-0.5"]]
)
def test_cli_bad_settings_exit_2_before_network(bad):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(404)

    mock = httpx.Client(transport=httpx.MockTransport(handler))
    client = FplClient(http=mock, base_url=BASE_URL)

    with pytest.raises(SystemExit) as exc:
        main(
            ["plan", "--team-id", "1", "--free-transfers", "2", "--source", "fpl_official", *bad],
            client=client,
            http=mock,
        )

    assert exc.value.code == 2
    assert seen == []


def test_cli_free_hit_header_shows_effective_horizon(capsys):
    exit_code = main(
        [
            "plan", "--team-id", "1", "--free-transfers", "2",
            "--source", "fpl_official", "--horizon", "5", "--chip", "freehit",
        ],
        client=_client(make_pool()),
        http=_dead_http(),
    )

    assert exit_code == 0
    assert "· horizon 1 ·" in capsys.readouterr().out



@pytest.fixture(autouse=True)
def _no_real_dotenv(monkeypatch, tmp_path):
    """Keep every CLI test away from the developer's real backend/.env and FPL_TEAM_ID."""
    monkeypatch.setattr(cli, "DOTENV_PATH", tmp_path / "absent.env")
    monkeypatch.delenv("FPL_TEAM_ID", raising=False)


def _plan_without_team_id(client):
    return main(
        ["plan", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "1"],
        client=client,
        http=_dead_http(),
    )


def test_team_id_defaults_to_env(monkeypatch, capsys):
    monkeypatch.setenv("FPL_TEAM_ID", "1")
    assert _plan_without_team_id(_client(make_pool())) == 0
    assert "Recommendation:" in capsys.readouterr().out


def test_team_id_read_from_dotenv_file(monkeypatch, tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("\ufeff# my team\nexport FPL_TEAM_ID='1'  # mine\n", encoding="utf-8")
    monkeypatch.setattr(cli, "DOTENV_PATH", env)
    assert _plan_without_team_id(_client(make_pool())) == 0
    assert "Recommendation:" in capsys.readouterr().out
    assert "FPL_TEAM_ID" not in os.environ  # .env never leaks into the process environment


def test_team_id_flag_overrides_env(monkeypatch):
    monkeypatch.setenv("FPL_TEAM_ID", "999")  # unknown team
    exit_code = main(
        ["plan", "--team-id", "1", "--free-transfers", "2", "--source", "fpl_official", "--horizon", "1"],
        client=_client(make_pool()),
        http=_dead_http(),
    )
    assert exit_code == 0


@pytest.mark.parametrize("env_text", ["", "FPL_TEAM_ID=\n"])
def test_missing_or_empty_team_id_exits_2_as_required(monkeypatch, tmp_path, capsys, env_text):
    env = tmp_path / ".env"
    env.write_text(env_text)
    monkeypatch.setattr(cli, "DOTENV_PATH", env)
    with pytest.raises(SystemExit) as exc:
        _plan_without_team_id(_client(make_pool()))
    assert exc.value.code == 2
    assert "required: --team-id" in capsys.readouterr().err


def test_non_numeric_saved_team_id_names_its_source(monkeypatch, capsys):
    monkeypatch.setenv("FPL_TEAM_ID", "abc")
    with pytest.raises(SystemExit) as exc:
        _plan_without_team_id(_client(make_pool()))
    assert exc.value.code == 2
    assert "FPL_TEAM_ID must be a number" in capsys.readouterr().err
