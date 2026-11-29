from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from moringa_pipeline.extract import find_files
from moringa_pipeline.settings import Settings, SourceConfig, load_pipeline_config

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_settings_read_from_environment(monkeypatch):
    monkeypatch.setenv("WAREHOUSE_HOST", "db.internal")
    monkeypatch.setenv("WAREHOUSE_PORT", "6543")
    monkeypatch.setenv("WAREHOUSE_PASSWORD", "p@ss/word")

    settings = Settings(_env_file=None)

    assert settings.warehouse_host == "db.internal"
    assert settings.warehouse_port == 6543
    url = settings.warehouse_url()
    assert url.host == "db.internal" and url.port == 6543
    # Special characters survive because URL.create escapes them.
    assert url.password == "p@ss/word"


def test_password_is_not_printed(monkeypatch):
    monkeypatch.setenv("WAREHOUSE_PASSWORD", "super-secret")

    settings = Settings(_env_file=None)

    assert "super-secret" not in settings.model_dump_json()
    assert "super-secret" not in repr(settings)
    assert "super-secret" not in settings.warehouse_url().render_as_string()


def test_pipeline_config_matches_the_provided_files():
    config = load_pipeline_config(REPO_ROOT / "conf" / "pipeline.yaml")
    data_dir = REPO_ROOT / "candidate_data"

    assert config.as_of_date == date(2026, 11, 20)
    assert set(config.sources) == {"leads", "applications", "payments", "campaigns"}
    assert set(config.reference) == {"program_fees", "intakes"}
    for name, source in config.all_sources().items():
        files = find_files(data_dir, name, source)
        assert [f.name for f in files] == [f"{name}.csv"]
        header = files[0].read_text(encoding="utf-8-sig").splitlines()[0].split(",")
        assert header == source.columns, name


@pytest.mark.parametrize(
    "bad",
    [
        {"pattern": "x.csv", "key": ["id"], "columns": ["id", "Bad Name"]},
        {"pattern": "x.csv", "key": ["id"], "columns": ["id", "id"]},
        {"pattern": "x.csv", "key": ["missing"], "columns": ["id"]},
    ],
    ids=["non-identifier column", "duplicate column", "key not in columns"],
)
def test_source_config_is_validated(bad):
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(bad)
