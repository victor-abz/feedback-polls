"""Runtime settings, read once from the environment."""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


@dataclass(frozen=True)
class Settings:
    """Immutable application settings."""

    data_dir: Path
    public_url: str
    # Kept out of repr(), so a logged settings object never shows them.
    admin_password: str = field(repr=False)
    session_secret: str = field(repr=False)
    # Google Search Console ownership proof: an HTML file name ("google1234abcd.html")
    # or a meta-tag token. Empty serves nothing.
    site_verification: str = ""
    # A whole room answers from behind one NAT address, so this stays generous.
    write_limit_per_minute: int = 1200
    # New device tokens one address may add to one slide per hour. Stops a script inventing
    # devices to stuff votes; a room of 30-60 people behind one NAT address still fits.
    new_devices_per_ip_per_slide: int = 200
    login_limit_per_5min: int = 10
    # A phone counts as "joined" while it polled the state endpoint this recently.
    presence_seconds: float = 20.0
    static_dir: Path = STATIC_DIR

    @property
    def db_path(self) -> Path:
        return self.data_dir / "feedback.db"

    def join_url(self, code: str) -> str:
        """The address people type or scan to answer a presentation."""
        return f"{self.public_url}/{code}"


def load_settings() -> Settings:
    """Build settings from env vars, with safe defaults for local runs."""
    secret = os.environ.get("SESSION_SECRET", "")
    if not secret:
        secret = secrets.token_urlsafe(32)
        logger.warning("SESSION_SECRET not set: admin sessions end on restart")
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not password:
        logger.warning("ADMIN_PASSWORD not set: admin login is disabled")
    elif len(password) < 16:
        logger.warning("ADMIN_PASSWORD is shorter than 16 characters: use a longer one")
    settings = Settings(
        data_dir=Path(os.environ.get("DATA_DIR", "/data")),
        public_url=os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/"),
        admin_password=password,
        session_secret=secret,
        site_verification=os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip(),
    )
    logger.info("DATA_DIR=%s db=%s", settings.data_dir, settings.db_path)
    return settings
