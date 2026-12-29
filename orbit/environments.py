import secrets
import shutil
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


# 每个选项保存为具体语言和时区，已建环境不受选项调整影响。
REGIONS = (
    ("自动跟随出口 IP", "auto", "auto"),
    ("中国大陆", "zh-CN", "Asia/Shanghai"),
    ("美国（纽约）", "en-US", "America/New_York"),
    ("英国", "en-GB", "Europe/London"),
    ("日本", "ja-JP", "Asia/Tokyo"),
)


@dataclass(frozen=True)
class Environment:
    id: int
    name: str
    headless: bool
    seed: int
    platform: str
    locale: str
    timezone: str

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

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def list(self) -> list[Environment]:
        with self.connect() as db:
            return [Environment(**row) for row in db.execute("SELECT * FROM environments ORDER BY id")]

    def create(self, name: str, headless: bool, locale: str = "auto", timezone: str = "auto") -> int:
        seed = secrets.randbelow(2**32 - 1) + 1
        with self.connect() as db:
            result = db.execute(
                "INSERT INTO environments (name, headless, seed, platform, locale, timezone) "
                "VALUES (?, ?, ?, 'windows', ?, ?)",
                (name, headless, seed, locale, timezone),
            )
            return result.lastrowid

    def update(self, env_id: int, name: str, headless: bool, locale: str, timezone: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE environments SET name = ?, headless = ?, locale = ?, timezone = ? WHERE id = ?",
                (name, headless, locale, timezone, env_id),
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
