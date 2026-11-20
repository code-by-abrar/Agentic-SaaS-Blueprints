"""Settings, read from environment variables."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_path: str
    max_length: int
    api_token: str


def load_settings() -> Settings:
    return Settings(
        db_path=os.getenv("NOTES_DB_PATH", "notes.db"),
        max_length=int(os.getenv("NOTES_MAX_LENGTH", "2000")),
        api_token=os.environ["NOTES_API_TOKEN"],
    )
