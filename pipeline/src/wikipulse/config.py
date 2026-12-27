"""Configuration loaded from WIKIPULSE_* environment variables."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """One settings object for the pipeline, with file locations derived from data_dir."""

    model_config = SettingsConfigDict(
        env_prefix="WIKIPULSE_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    contact: str = ""
    pageviews_base_url: str = "https://wikimedia.org/api/rest_v1"
    pagecounts_base_url: str = "https://dumps.wikimedia.org/other/pagecounts-raw"
    summary_base_url: str = "https://en.wikipedia.org/api/rest_v1"
    request_delay_seconds: float = Field(default=0.5, ge=0, le=300)
    request_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    max_retries: int = Field(default=4, ge=0, le=8)
    data_dir: Path = _REPO_ROOT / "data"
    site_url: str = ""
    history_days: int = Field(default=1825, ge=1)
    denylist: str = ""
    z_threshold: float = 3.0
    minimum_views: int = 1000
    candidate_window_days: int = 28
    rank_mover_delta: int = 100
    watchlist_days: int = 14
    candidate_history_days: int = Field(default=400, ge=35)
    max_candidates_per_day: int = Field(default=200, ge=0)
    max_article_files: int = Field(default=12000, ge=0)
    apply_classifier: bool = False
    publish_ingest_days: int = Field(default=35, ge=1)
    publish_window_days: int = Field(default=7, ge=1)
    archive_days: int = Field(default=120, ge=0, le=500)
    archive_histories: int = Field(default=20, ge=0, le=500)
    archive_legacy_hours: int = Field(default=2, ge=0, le=24)
    archive_reserve_mb: int = Field(default=4096, ge=512)
    archive_daily_mb: int = Field(default=1024, ge=0)
    archive_load_per_cpu: float = Field(default=0.9, gt=0)
    heavy_challengers: bool = False
    backup_secret: Path | None = None
    backup_dir: Path | None = None
    backup_keep: int = Field(default=7, ge=2)
    release_dir: Path | None = None
    alert_url: str = ""
    mirror_dir: Path | None = None
    mirror_daily_mb: int = Field(default=2048, ge=1280)

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "wikipulse.duckdb"

    @property
    def parquet_dir(self) -> Path:
        return self.data_dir / "parquet"

    @property
    def export_dir(self) -> Path:
        return self.data_dir / "export"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def denylist_items(self) -> frozenset[str]:
        return frozenset(item.strip() for item in self.denylist.split(",") if item.strip())
