from datetime import date
from pathlib import Path

from moringa_pipeline.settings import Settings, load_pipeline_config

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


def test_pipeline_config_lists_all_sources():
    config = load_pipeline_config(REPO_ROOT / "conf" / "pipeline.yaml")

    assert config.as_of_date == date(2026, 11, 20)
    assert set(config.sources) == {"leads", "applications", "payments", "campaigns"}
    assert set(config.reference) == {"program_fees", "intakes"}
    assert config.sources["campaigns"].key == ["campaign", "month"]
    for source in {**config.sources, **config.reference}.values():
        assert (REPO_ROOT / "candidate_data" / source.file).exists()
