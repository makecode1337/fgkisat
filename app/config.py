"""Application settings loaded from environment variables and an optional .env file.

Secrets (METRIX_INTEGRATION_CODE) are held as SecretStr so they are never printed by
repr() or logged accidentally.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Personal code from Metrix account settings ("Integration code"). Required for fetching:
    # the competitions API takes it as a query parameter. Never log it, cache it, store it or
    # put it in the site: only app.metrix.api sends it, and error messages are scrubbed of it.
    metrix_integration_code: SecretStr | None = None

    http_user_agent: str = "fgkisat/0.1 (local version; +https://github.com/makecode1337/fgkisat)"
    metrix_base_url: str = "https://discgolfmetrix.com"
    nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    # Driving distances/routes. Sends home coordinates to this server; set
    # DRIVING_ENABLED=false to use straight-line distance only.
    osrm_base_url: str = "https://router.project-osrm.org"
    driving_enabled: bool = True

    # Minimum seconds between requests to the same host (1 req/s max).
    min_request_interval_s: float = Field(default=1.1, ge=1.0)

    # Metrix allows one competitions request every few hours. Both limits are floors: smaller
    # values are raised to them.
    sync_interval_hours: float = Field(default=3.0)
    # The local version's own scheduler. Set AUTO_SYNC=false when the same Integration code
    # also feeds the published site, so the two do not both fetch; "Päivitä" still works.
    auto_sync: bool = True
    # Metrix's comment field, shown by the local version. Organisers write names and phone
    # numbers there. The publish workflow sets STORE_COMMENTS=false: the public file never
    # has comments, and its database is kept in the Actions cache, which other workflows of
    # a public repository can read.
    store_comments: bool = True
    manual_refresh_cooldown_s: int = 3600  # "Päivitä" in the local version, counted from the last run
    # One request covers at most 365 days, including the week the sync looks back.
    window_months: int = Field(default=6, ge=1, le=11)

    country_code: str = "FI"

    data_dir: Path = PROJECT_ROOT / "data"

    @field_validator("metrix_integration_code", mode="before")
    @classmethod
    def _strip_code(cls, v):
        """Stray spaces or a line break around the code (easy to paste) are removed here, once,
        so the request, the scrubbing of messages and the leak checks all use the same value."""
        if isinstance(v, SecretStr):
            v = v.get_secret_value()
        if isinstance(v, str):
            return v.strip() or None
        return v

    @field_validator("sync_interval_hours")
    @classmethod
    def _min_interval(cls, v: float) -> float:
        return max(3.0, v)

    @field_validator("manual_refresh_cooldown_s")
    @classmethod
    def _min_cooldown(cls, v: int) -> int:
        return max(3600, v)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.cache_dir.mkdir(parents=True, exist_ok=True)
    return s
