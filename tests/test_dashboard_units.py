"""Dashboard pieces that need no database: formatting, colours, access config."""

from pathlib import Path

import pytest

from moringa_bi import figures
from moringa_bi.auth import load_access, secret

USERS_FILE = Path(__file__).resolve().parents[1] / "conf" / "dashboard_users.yaml"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, "–"), (0, "0"), (1284, "1,284"), (9_999, "9,999"), (12_900, "12.9K"),
     (4_200_000, "4.2M"), (25_500_000_000, "25.5B"), (-20_000, "-20.0K")],
)  # fmt: skip
def test_compact_numbers(value, expected):
    assert figures.compact(value) == expected


def test_kes_and_percent():
    assert figures.kes(210_000) == "KES 210.0K"
    assert figures.kes(8_999) == "KES 8,999"
    assert figures.pct(18.456) == "18.5%"
    assert figures.pct(float("nan")) == "–"


def test_channel_colours_follow_the_channel_not_its_position():
    # Filtering out Facebook must not repaint Google Ads.
    assert figures.channel_color("Google Ads", "light") == "#f47230"
    assert figures.channel_color("Google Ads", "dark") == "#e76624"
    assert figures.channel_color("Facebook", "light") != figures.channel_color("TikTok", "light")


def test_shipped_access_config():
    access = load_access(USERS_FILE)

    assert "revenue" not in access.roles["admissions"]
    assert "revenue" in access.roles["finance"]
    assert all("password" not in u for u in access.users.values())  # names env vars only


def test_bad_access_config_is_refused(tmp_path):
    path = tmp_path / "users.yaml"
    path.write_text("roles: {sales: [funnel, payroll]}\nusers: {}\n")

    with pytest.raises(ValueError, match="unknown views"):
        load_access(path)


def test_secret_reads_environment_first(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("FROM_FILE=file-value\nBOTH=file\n")
    monkeypatch.setenv("BOTH", "environment")

    assert secret("FROM_FILE") == "file-value"
    assert secret("BOTH") == "environment"
    assert secret("MISSING") is None
