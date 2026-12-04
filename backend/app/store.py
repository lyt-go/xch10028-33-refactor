"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            # 完挖归档回执台账：以完挖号为主键，重试取回第一次回执，不另造验收。
            db.execute(
                "CREATE TABLE IF NOT EXISTS archive_completions ("
                "completion_no TEXT PRIMARY KEY, scope TEXT NOT NULL, "
                "scope_key TEXT NOT NULL, trench_id INTEGER, trench_code TEXT, "
                "feature_id INTEGER, feature_code TEXT, record TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    # --- 完挖归档回执台账（幂等） ---

    def save_archive_completion(self, record: dict) -> None:
        """写入一条完挖归档记录；完挖号冲突时由主键保证不产生第二条验收。"""
        with closing(self.connect()) as db:
            db.execute(
                "INSERT INTO archive_completions "
                "(completion_no, scope, scope_key, trench_id, trench_code, "
                "feature_id, feature_code, record, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    record["completion_no"], record.get("scope", "trench"),
                    record.get("scope_key", ""), record.get("trench_id"),
                    record.get("trench_code"), record.get("feature_id"),
                    record.get("feature_code"),
                    json.dumps(record, ensure_ascii=False), record.get("created_at", ""),
                ),
            )
            db.commit()

    def get_archive_completion(self, completion_no: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT record FROM archive_completions WHERE completion_no=?",
                (completion_no,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def list_archive_completions(self, trench_code: str | None = None) -> list[dict]:
        sql = "SELECT record FROM archive_completions"
        params: tuple = ()
        if trench_code:
            sql += " WHERE trench_code=?"
            params = (trench_code,)
        sql += " ORDER BY rowid"
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
        return [json.loads(row[0]) for row in rows]

    def count_archive_completions(self) -> int:
        with closing(self.connect()) as db:
            return db.execute("SELECT COUNT(*) FROM archive_completions").fetchone()[0]

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
