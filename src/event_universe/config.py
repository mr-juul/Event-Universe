from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

DEFAULT_DATABASE = Path("var") / "event_universe.sqlite3"
_SHADOW_OFF_VALUES = {"0", "false", "off", "no"}
_TRUE_VALUES = {"1", "true", "on", "yes"}
ENVIRONMENTS = ("local", "staging", "production")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    """Runtime configuration from environment variables only. Secrets are never part of it: credentials are read
    by the component that needs them, from the variable its profile names, at the moment of use.

    Profiles (EVENT_UNIVERSE_ENV): ``local`` (default; behaviour unchanged), ``staging`` and ``production``.
    Online profiles do not migrate implicitly, mark cookies Secure and keep backups outside the code directory."""
    database_path: Path
    shadow_mode: bool
    environment: str = "local"
    auto_migrate: bool = True
    cookie_secure: bool = False
    trust_proxy: bool = False
    backup_dir: Path | None = None
    log_dir: Path | None = None
    media_dir: Path | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        database = Path(env.get("EVENT_UNIVERSE_DB") or DEFAULT_DATABASE)
        # Anything other than an explicit "off" value keeps shadow mode on.
        shadow_raw = env.get("EVENT_UNIVERSE_SHADOW_MODE", "1").strip().lower()
        environment = (env.get("EVENT_UNIVERSE_ENV") or "local").strip().lower()
        if environment not in ENVIRONMENTS:
            raise ConfigError(f"EVENT_UNIVERSE_ENV must be one of {', '.join(ENVIRONMENTS)}")
        online = environment != "local"

        def flag(name: str, default: bool) -> bool:
            raw = env.get(name)
            return default if raw is None or not raw.strip() else raw.strip().lower() in _TRUE_VALUES

        def folder(name: str) -> Path | None:
            raw = env.get(name)
            return Path(raw) if raw and raw.strip() else None

        return cls(database_path=database, shadow_mode=shadow_raw not in _SHADOW_OFF_VALUES,
                   environment=environment, auto_migrate=flag("EVENT_UNIVERSE_AUTO_MIGRATE", not online),
                   cookie_secure=flag("EVENT_UNIVERSE_COOKIE_SECURE", online),
                   trust_proxy=flag("EVENT_UNIVERSE_TRUST_PROXY", False),
                   backup_dir=folder("EVENT_UNIVERSE_BACKUP_DIR"), log_dir=folder("EVENT_UNIVERSE_LOG_DIR"),
                   media_dir=folder("EVENT_UNIVERSE_MEDIA_DIR"))

    @property
    def backups(self) -> Path:
        return self.backup_dir or self.database_path.resolve().parent / "backups"

    @property
    def logs(self) -> Path:
        return self.log_dir or self.database_path.resolve().parent / "log"

    @property
    def media(self) -> Path:
        """Media files belong to one database (the demo database never shares the real media folder)."""
        return self.media_dir or self.database_path.resolve().parent / f"{self.database_path.stem}_media"

    def problems(self) -> list[str]:
        """Configuration that is unsafe for the selected profile (reported by `health`; never auto-corrected)."""
        out = []
        if not self.shadow_mode:
            out.append("Shadow Mode is off; it must stay on until publication is approved")
        if self.environment != "local":
            if not self.database_path.is_absolute():
                out.append("online profiles need an absolute EVENT_UNIVERSE_DB path")
            if not self.cookie_secure:
                out.append("online profiles need Secure cookies (HTTPS)")
            if self.backup_dir is None:
                out.append("online profiles need EVENT_UNIVERSE_BACKUP_DIR on a separate disk or mount")
        return out
