import json
import secrets
import shutil
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


MAX_ENVIRONMENTS = 10


@dataclass(frozen=True)
class Environment:
    id: int
    number: str
    name: str
    headless: bool
    seed: int
    platform: str


class EnvironmentStore:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.database = data_dir / "environments.sqlite3"
        self.profiles = data_dir / "profiles"
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS environments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (id BETWEEN 1 AND 999999),
                    number TEXT NOT NULL,
                    name TEXT NOT NULL,
                    headless INTEGER NOT NULL,
                    seed INTEGER NOT NULL,
                    platform TEXT NOT NULL,
                    locale TEXT NOT NULL,
                    timezone TEXT NOT NULL
                )
            """)
            if not any(row["name"] == "number" for row in db.execute("PRAGMA table_info(environments)")):
                db.execute("ALTER TABLE environments ADD COLUMN number TEXT")
                db.execute("UPDATE environments SET number = printf('%06d', id)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS env_number ON environments(number)")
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
            rows = db.execute("SELECT id, number, name, headless, seed, platform FROM environments ORDER BY id")
            return [Environment(**row) for row in rows]

    def create(self, name: str, headless: bool) -> int:
        seed = secrets.randbelow(2**32 - 1) + 1
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM environments").fetchone()[0] >= MAX_ENVIRONMENTS:
                raise RuntimeError(f"最多添加 {MAX_ENVIRONMENTS} 个环境。")
            # 从随机位置开始，冲突时顺序查找空闲编号。
            start = secrets.randbelow(900_000)
            for offset in range(900_000):
                number = str(100_000 + (start + offset) % 900_000)
                if not db.execute("SELECT 1 FROM environments WHERE number = ?", (number,)).fetchone():
                    break
            else:
                raise RuntimeError("六位环境编号已用完。")
            result = db.execute(
                "INSERT INTO environments (number, name, headless, seed, platform, locale, timezone) "
                "VALUES (?, ?, ?, ?, 'windows', 'auto', 'auto')",
                (number, name, headless, seed),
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

    def reset(self, env_id: int) -> None:
        profile = self.profile(env_id)
        if profile.exists():
            shutil.rmtree(profile)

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
