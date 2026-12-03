"""SQLite-backed .per experiment project files."""
import json
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1


class ProjectManager:
    @staticmethod
    def create(path):
        path = Path(path)
        if path.suffix.lower() != ".per":
            path = path.with_suffix(".per")
        if path.exists():
            raise FileExistsError(path)
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE project (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("""CREATE TABLE measurements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL, created_at TEXT NOT NULL,
                settings_json TEXT NOT NULL, x_json TEXT NOT NULL, y_json TEXT NOT NULL
            )""")
            db.execute("INSERT INTO project VALUES (?, ?)", ("schema_version", json.dumps(SCHEMA_VERSION)))
            db.execute("INSERT INTO project VALUES (?, ?)", ("metadata", json.dumps({"name": path.stem})))
        return path

    @staticmethod
    def validate(path):
        with sqlite3.connect(path) as db:
            row = db.execute("SELECT value FROM project WHERE key='schema_version'").fetchone()
            if not row or json.loads(row[0]) != SCHEMA_VERSION:
                raise ValueError("Unsupported or invalid .per project file.")
            db.execute("SELECT id, label, created_at, settings_json, x_json, y_json FROM measurements LIMIT 0")
        return True

    @staticmethod
    def list_measurements(path):
        with sqlite3.connect(path) as db:
            rows = db.execute("SELECT id, label, created_at, settings_json, x_json, y_json FROM measurements ORDER BY id").fetchall()
        return [{"id": r[0], "label": r[1], "created_at": r[2], "settings": json.loads(r[3]), "x": json.loads(r[4]), "y": json.loads(r[5])} for r in rows]

    @staticmethod
    def save_settings(path, settings):
        with sqlite3.connect(path) as db:
            db.execute("INSERT OR REPLACE INTO project(key, value) VALUES (?, ?)",
                       ("experiment_settings", json.dumps(settings, ensure_ascii=False)))

    @staticmethod
    def load_settings(path):
        with sqlite3.connect(path) as db:
            row = db.execute("SELECT value FROM project WHERE key='experiment_settings'").fetchone()
        return json.loads(row[0]) if row else {}

    @staticmethod
    def add_measurement(path, label, settings, x, y):
        if not x or len(x) != len(y):
            return
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO measurements(label, created_at, settings_json, x_json, y_json) VALUES (?, datetime('now'), ?, ?, ?)",
                       (label, json.dumps(settings, ensure_ascii=False), json.dumps(list(x)), json.dumps(list(y))))
