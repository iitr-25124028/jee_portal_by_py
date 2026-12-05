"""SQLite database initialization and connection helpers for JEE Exam Portal."""

import os
import sqlite3
from contextlib import contextmanager

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jee_portal.db")


def get_db_path() -> str:
    return os.environ.get("JEE_DB_PATH", DEFAULT_DB_PATH)


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def db_session(db_path: str | None = None):
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('student', 'admin', 'volunteer')),
    target_exam TEXT DEFAULT 'JEE Main & Advanced 2027',
    roll_number TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quizzes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    exam_type TEXT NOT NULL DEFAULT 'JEE Main',
    duration_minutes INTEGER NOT NULL DEFAULT 60,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    partial_marking INTEGER NOT NULL DEFAULT 1,
    is_published INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    paper_status TEXT NOT NULL DEFAULT 'draft',
    review_note TEXT NOT NULL DEFAULT '',
    submitted_at TEXT
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
    question_order INTEGER NOT NULL DEFAULT 1,
    subject TEXT NOT NULL DEFAULT 'Physics',
    question_type TEXT NOT NULL CHECK(question_type IN ('single', 'multiple', 'numerical')),
    prompt TEXT NOT NULL,
    image_url TEXT NOT NULL DEFAULT '',
    options_json TEXT NOT NULL DEFAULT '[]',
    correct_answer_json TEXT NOT NULL,
    tolerance REAL NOT NULL DEFAULT 0.0,
    marks REAL NOT NULL DEFAULT 4.0,
    negative_marks REAL NOT NULL DEFAULT 1.0,
    explanation TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('in_progress', 'submitted')) DEFAULT 'in_progress',
    started_at TEXT NOT NULL,
    submitted_at TEXT,
    total_time_seconds INTEGER NOT NULL DEFAULT 0,
    score REAL NOT NULL DEFAULT 0.0,
    max_score REAL NOT NULL DEFAULT 0.0,
    correct_count INTEGER NOT NULL DEFAULT 0,
    partial_count INTEGER NOT NULL DEFAULT 0,
    wrong_count INTEGER NOT NULL DEFAULT 0,
    unattempted_count INTEGER NOT NULL DEFAULT 0,
    accuracy REAL NOT NULL DEFAULT 0.0,
    UNIQUE(quiz_id, user_id)
);

CREATE TABLE IF NOT EXISTS attempt_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    answer_json TEXT NOT NULL DEFAULT 'null',
    time_spent_seconds INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL DEFAULT 'not_visited',
    is_correct INTEGER NOT NULL DEFAULT 0,
    is_partial INTEGER NOT NULL DEFAULT 0,
    is_attempted INTEGER NOT NULL DEFAULT 0,
    marks_awarded REAL NOT NULL DEFAULT 0.0,
    UNIQUE(attempt_id, question_id)
);

CREATE INDEX IF NOT EXISTS idx_questions_quiz ON questions(quiz_id, question_order);
CREATE INDEX IF NOT EXISTS idx_attempts_quiz ON attempts(quiz_id, status);
CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id, status);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""


def _rebuild_users_table_for_volunteer(path: str) -> None:
    """SQLite cannot alter a CHECK constraint, so rebuild `users` (12-step procedure)."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        sql = (conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone() or [""])[0] or ""
        if "volunteer" in sql:
            return
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN")
        try:
            conn.execute(
                """
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('student', 'admin', 'volunteer')),
                    target_exam TEXT DEFAULT 'JEE Main & Advanced 2027',
                    roll_number TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT INTO users_new (id, name, email, password_hash, role, target_exam, roll_number, created_at) "
                "SELECT id, name, email, password_hash, role, target_exam, roll_number, created_at FROM users"
            )
            conn.execute("DROP TABLE users")
            conn.execute("ALTER TABLE users_new RENAME TO users")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    path = db_path or get_db_path()
    with db_session(path) as conn:
        conn.executescript(SCHEMA_SQL)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(questions)").fetchall()}
        if "image_url" not in cols:
            conn.execute("ALTER TABLE questions ADD COLUMN image_url TEXT NOT NULL DEFAULT ''")

        # --- Volunteer layer migration (paper review workflow) ---
        qcols = {row[1] for row in conn.execute("PRAGMA table_info(quizzes)").fetchall()}
        if "paper_status" not in qcols:
            # Existing papers: published ones stay published, unpublished ones become drafts.
            conn.execute("ALTER TABLE quizzes ADD COLUMN paper_status TEXT NOT NULL DEFAULT 'draft'")
            conn.execute("UPDATE quizzes SET paper_status = CASE WHEN is_published = 1 THEN 'published' ELSE 'draft' END")
        if "review_note" not in qcols:
            conn.execute("ALTER TABLE quizzes ADD COLUMN review_note TEXT NOT NULL DEFAULT ''")
        if "submitted_at" not in qcols:
            conn.execute("ALTER TABLE quizzes ADD COLUMN submitted_at TEXT")
    _rebuild_users_table_for_volunteer(path)
