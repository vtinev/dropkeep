"""Installs from before the rename to Dropkeep keep using their pricewatch.db."""

from dropkeep.config import Settings


def test_new_install_uses_dropkeep_db(tmp_path):
    settings = Settings(data_dir=tmp_path, database_url="")
    assert settings.database_url.endswith(f"{tmp_path}/dropkeep.db")


def test_existing_pricewatch_db_is_kept(tmp_path):
    (tmp_path / "pricewatch.db").touch()
    settings = Settings(data_dir=tmp_path, database_url="")
    assert settings.database_url.endswith(f"{tmp_path}/pricewatch.db")


def test_dropkeep_db_wins_when_both_exist(tmp_path):
    (tmp_path / "pricewatch.db").touch()
    (tmp_path / "dropkeep.db").touch()
    settings = Settings(data_dir=tmp_path, database_url="")
    assert settings.database_url.endswith(f"{tmp_path}/dropkeep.db")
