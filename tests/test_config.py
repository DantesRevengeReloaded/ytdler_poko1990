from app.core.config import Settings


def test_default_settings():
    settings = Settings(_env_file=None)
    assert settings.app_name == "PokoDL Web"
    assert settings.db_backend == "sqlite"
    assert settings.download_dir
    assert isinstance(settings.spotify_client_id, str)
    assert isinstance(settings.spotify_client_secret, str)


def test_spotify_settings_loaded():
    settings = Settings()
    assert isinstance(settings.spotify_client_id, str)
    assert isinstance(settings.spotify_client_secret, str)
    if settings.spotify_client_id:
        assert len(settings.spotify_client_id) > 10
    if settings.spotify_client_secret:
        assert len(settings.spotify_client_secret) > 10
