"""SQLite tracker: every job seen on any site, its score and status.

Statuses: new, shortlisted, skipped, applied, external, check_manually, failed
"""

import csv
import sqlite3
from datetime import date, datetime
from pathlib import Path

from .config import DATA_DIR

DB_PATH = DATA_DIR / "jobs.db"
FIELDS = ["site", "job_id", "title", "company", "location", "experience", "posted",
          "url", "easy_apply", "score", "status", "notes", "found_at", "updated_at", "applied_at"]


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            site TEXT NOT NULL, job_id TEXT NOT NULL,
            title TEXT, company TEXT, location TEXT, experience TEXT, posted TEXT,
            url TEXT, easy_apply INTEGER, description TEXT,
            score INTEGER, status TEXT DEFAULT 'new', notes TEXT,
            found_at TEXT, updated_at TEXT, applied_at TEXT,
            PRIMARY KEY (site, job_id)
        )""")
    return c


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def add_job(job: dict) -> bool:
    """Insert a scraped job. Returns True if it was not seen before."""
    with _conn() as c:
        cur = c.execute(
            """INSERT OR IGNORE INTO jobs (site, job_id, title, company, location, experience,
               posted, url, easy_apply, status, found_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?, 'new', ?, ?)""",
            (job["site"], job["job_id"], job.get("title"), job.get("company"), job.get("location"),
             job.get("experience"), job.get("posted"), job.get("url"),
             int(bool(job.get("easy_apply"))), _now(), _now()))
        return cur.rowcount == 1


def get_job(site: str, job_id: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM jobs WHERE site=? AND job_id=?", (site, job_id)).fetchone()
        return dict(row) if row else None


def update_job(site: str, job_id: str, **fields) -> bool:
    allowed = {"title", "company", "location", "experience", "url", "easy_apply",
               "description", "score", "status", "notes", "applied_at"}
    fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if fields.get("status") == "applied" and "applied_at" not in fields:
        fields["applied_at"] = _now()
    if not fields:
        return False
    fields["updated_at"] = _now()
    sets = ", ".join(f"{k}=?" for k in fields)
    with _conn() as c:
        cur = c.execute(f"UPDATE jobs SET {sets} WHERE site=? AND job_id=?",
                        (*fields.values(), site, job_id))
        return cur.rowcount == 1


def list_jobs(status: str | None = None, site: str | None = None, limit: int = 50) -> list[dict]:
    q, args = "SELECT " + ", ".join(FIELDS) + " FROM jobs WHERE 1=1", []
    if status:
        q += " AND status=?"
        args.append(status)
    if site:
        q += " AND site=?"
        args.append(site)
    q += " ORDER BY COALESCE(score, -1) DESC, found_at DESC LIMIT ?"
    args.append(limit)
    with _conn() as c:
        return [dict(r) for r in c.execute(q, args).fetchall()]


def applied_today() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM jobs WHERE status='applied' AND applied_at LIKE ?",
                         (f"{date.today().isoformat()}%",)).fetchone()[0]


def stats() -> dict:
    with _conn() as c:
        rows = c.execute("SELECT site, status, COUNT(*) n FROM jobs GROUP BY site, status").fetchall()
    out: dict = {}
    for r in rows:
        out.setdefault(r["site"], {})[r["status"]] = r["n"]
    return {"by_site": out, "applied_today": applied_today()}


def export_csv(path: Path | None = None) -> Path:
    path = path or DATA_DIR / "jobs.csv"
    rows = list_jobs(limit=100000)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    return path
