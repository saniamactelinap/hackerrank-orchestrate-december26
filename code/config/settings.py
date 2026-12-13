"""Central configuration and immutable dataset path definitions."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def resolve_repo_root() -> Path:
    """Resolve repository root from this module's location (code/config/settings.py)."""
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class DatasetPaths:
    """Immutable paths to all supplied read-only challenge datasets."""

    dataset_dir: Path

    @property
    def marketing_requests_csv(self) -> Path:
        return self.dataset_dir / "marketing_requests.csv"

    @property
    def sample_marketing_requests_csv(self) -> Path:
        return self.dataset_dir / "sample_marketing_requests.csv"

    @property
    def sample_output_csv(self) -> Path:
        return self.dataset_dir / "sample_output.csv"

    @property
    def campaign_briefs_dir(self) -> Path:
        return self.dataset_dir / "campaign_briefs"

    @property
    def media_dir(self) -> Path:
        return self.dataset_dir / "media"

    @property
    def ads_db(self) -> Path:
        return self.dataset_dir / "ads.sqlite"

    @property
    def case_scopes_db(self) -> Path:
        return self.dataset_dir / "case_scopes.sqlite"

    @property
    def delivery_report_db(self) -> Path:
        return self.dataset_dir / "delivery_report.sqlite"

    @property
    def outcome_reports_db(self) -> Path:
        return self.dataset_dir / "outcome_reports.sqlite"

    @property
    def secondary_reports_db(self) -> Path:
        return self.dataset_dir / "secondary_reports.sqlite"

    @property
    def ad_limits_db(self) -> Path:
        return self.dataset_dir / "ad_limits.sqlite"

    @property
    def ab_tests_db(self) -> Path:
        return self.dataset_dir / "ab_tests.sqlite"

    @property
    def video_segment_metrics_db(self) -> Path:
        return self.dataset_dir / "video_segment_metrics.sqlite"


@dataclass(frozen=True)
class Settings:
    """Application runtime settings."""

    repo_root: Path = field(default_factory=resolve_repo_root)
    dataset_dir: Path | None = None
    output_csv_path: Path | None = None
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "mock"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", ""))
    max_concurrency: int = field(default_factory=lambda: int(os.getenv("MAX_CONCURRENCY", "4")))

    @property
    def paths(self) -> DatasetPaths:
        ds = self.dataset_dir if self.dataset_dir is not None else (self.repo_root / "dataset")
        return DatasetPaths(dataset_dir=ds)

    @property
    def code_dir(self) -> Path:
        return self.repo_root / "code"

    @property
    def default_output_csv(self) -> Path:
        return self.output_csv_path if self.output_csv_path is not None else (self.repo_root / "output.csv")


def get_settings(repo_root: Path | None = None, dataset_dir: Path | None = None) -> Settings:
    """Create a Settings instance with optional root/dataset overrides."""
    root = repo_root if repo_root is not None else resolve_repo_root()
    return Settings(repo_root=root, dataset_dir=dataset_dir)
