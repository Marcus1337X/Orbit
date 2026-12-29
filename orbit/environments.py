import json
import secrets
import shutil
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Environment:
    id: int
    name: str
    headless: bool
    seed: int
    platform: str

    @property
    def number(self) -> str:
        return f"{self.id:06d}"


class EnvironmentStore:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.database = data_dir / "environments.sqlite3"
        self.profiles = data_dir / "profiles"
        with self.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS environments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (id BETWEEN 1 AND 999999),
                    name TEXT NOT NULL,
                    headless INTEGER NOT NULL,
                    seed INTEGER NOT NULL,
                    platform TEXT NOT NULL,
                    locale TEXT NOT NULL,
                    timezone TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS fingerprints (
                    env_id INTEGER PRIMARY KEY REFERENCES environments(id) ON DELETE CASCADE,
                    snapshot TEXT NOT NULL
                )
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def fingerprints(self) -> dict[int, dict]:
        with self.connect() as db:
            return {key: json.loads(data) for key, data in db.execute("SELECT env_id, snapshot FROM fingerprints")}

    def save_fingerprint(self, env_id: int, values: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO fingerprints VALUES (?, ?)", (env_id, json.dumps(values)))

    def list(self) -> list[Environment]:
        with self.connect() as db:
            return [Environment(**row) for row in db.execute("SELECT id, name, headless, seed, platform FROM environments ORDER BY id")]

    def create(self, name: str, headless: bool) -> int:
        seed = secrets.randbelow(2**32 - 1) + 1
        with self.connect() as db:
            result = db.execute(
                "INSERT INTO environments (name, headless, seed, platform, locale, timezone) "
                "VALUES (?, ?, ?, 'windows', 'auto', 'auto')",
                (name, headless, seed),
            )
            return result.lastrowid

    def update(self, env_id: int, name: str, headless: bool) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE environments SET name = ?, headless = ? WHERE id = ?",
                (name, headless, env_id),
            )

    def profile(self, env_id: int) -> Path:
        return self.profiles / f"{env_id:06d}"

    def delete(self, env_id: int) -> None:
        profile = self.profile(env_id)
        parked = profile.with_suffix(".deleting")
        moved = False
        try:
            with self.connect() as db:
                db.execute("DELETE FROM environments WHERE id = ?", (env_id,))
                if profile.exists():
                    profile.rename(parked)
                    moved = True
        except Exception:
            if moved:
                parked.rename(profile)
            raise
        if moved:
            shutil.rmtree(parked)
