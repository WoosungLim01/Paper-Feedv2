"""
PaperFeed v2 — SQLite Database Layer
6 tables (3NF normalized):
  runs, papers, authors, paper_authors,
  categories, paper_categories
"""

import sqlite3
import os
import json
from datetime import datetime, timezone
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", "data/paperfeed.db")

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ── 1. runs ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS runs (
    run_id            TEXT    PRIMARY KEY,
    executed_at       TEXT    NOT NULL,
    keywords_used     TEXT    NOT NULL,
    collection_mode   TEXT    NOT NULL,
    date_from         TEXT,
    date_to           TEXT,
    source_arxiv_raw  INTEGER NOT NULL DEFAULT 0,
    source_s2_raw     INTEGER NOT NULL DEFAULT 0,
    source_oa_raw     INTEGER NOT NULL DEFAULT 0,
    source_arxiv_new  INTEGER NOT NULL DEFAULT 0,
    source_s2_new     INTEGER NOT NULL DEFAULT 0,
    source_oa_new     INTEGER NOT NULL DEFAULT 0,
    total_new         INTEGER NOT NULL DEFAULT 0,
    completed_at      TEXT
);

-- ── 2. papers ────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS papers (
    -- Keys
    doi               TEXT,
    arxiv_id          TEXT,

    -- Core content
    title             TEXT    NOT NULL,
    abstract          TEXT,
    year              INTEGER,
    date              TEXT,

    -- Authors (denormalized for fast access)
    first_author      TEXT,
    authors_raw       TEXT    DEFAULT '[]',  -- JSON array

    -- URLs
    url               TEXT,
    pdf_url           TEXT,

    -- Source tracking
    source            TEXT    NOT NULL,
    source_count      INTEGER NOT NULL DEFAULT 1,
    source_hits       TEXT    NOT NULL DEFAULT '[]',  -- JSON array

    -- Classification (denormalized for fast access)
    categories_raw    TEXT    DEFAULT '[]',  -- JSON array
    journal           TEXT,
    paper_type        TEXT,

    -- Metrics
    citation_count    INTEGER NOT NULL DEFAULT 0,

    -- Pipeline meta
    run_id            TEXT    NOT NULL,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL,

    -- Constraints
    PRIMARY KEY (doi, arxiv_id),
    CHECK (doi IS NOT NULL OR arxiv_id IS NOT NULL),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_papers_doi
    ON papers(doi) WHERE doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_papers_arxiv_id
    ON papers(arxiv_id) WHERE arxiv_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_papers_date
    ON papers(date);
CREATE INDEX IF NOT EXISTS idx_papers_year
    ON papers(year);
CREATE INDEX IF NOT EXISTS idx_papers_first_author
    ON papers(first_author);

-- ── 3. authors ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS authors (
    author_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT    NOT NULL,
    normalized_name   TEXT    NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_authors_normalized
    ON authors(normalized_name);

-- ── 4. paper_authors ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS paper_authors (
    doi               TEXT,
    arxiv_id          TEXT,
    author_id         INTEGER NOT NULL,
    author_position   INTEGER NOT NULL,

    PRIMARY KEY (doi, arxiv_id, author_id),
    FOREIGN KEY (doi, arxiv_id)
        REFERENCES papers(doi, arxiv_id) ON DELETE CASCADE,
    FOREIGN KEY (author_id)
        REFERENCES authors(author_id)
);

-- ── 5. categories ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS categories (
    category_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT    NOT NULL UNIQUE,
    source_type       TEXT    NOT NULL
);

-- ── 6. paper_categories ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS paper_categories (
    doi               TEXT,
    arxiv_id          TEXT,
    category_id       INTEGER NOT NULL,

    PRIMARY KEY (doi, arxiv_id, category_id),
    FOREIGN KEY (doi, arxiv_id)
        REFERENCES papers(doi, arxiv_id) ON DELETE CASCADE,
    FOREIGN KEY (category_id)
        REFERENCES categories(category_id)
);
"""


# ── Connection ────────────────────────────────────────────────

def get_connection() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_db():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_tables() -> None:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with get_db() as conn:
        conn.executescript(SCHEMA_SQL)
    print(f"[DB] Tables initialized → {DB_PATH}")


# ── Key set loaders (for fast in-memory dedup) ────────────────

def get_all_doi_set(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT doi FROM papers WHERE doi IS NOT NULL"
    ).fetchall()
    return {row[0] for row in rows}


def get_all_arxiv_id_set(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT arxiv_id FROM papers WHERE arxiv_id IS NOT NULL"
    ).fetchall()
    return {row[0] for row in rows}


# ── runs CRUD ─────────────────────────────────────────────────

def insert_run_placeholder(run_id: str,
                            executed_at: str,
                            keywords_used: str,
                            collection_mode: str,
                            date_from: str,
                            date_to: str) -> None:
    """Insert a minimal run record before batch starts (satisfies FK)."""
    with get_db() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO runs (
                run_id, executed_at, keywords_used,
                collection_mode, date_from, date_to,
                source_arxiv_raw, source_s2_raw, source_oa_raw,
                source_arxiv_new, source_s2_new, source_oa_new,
                total_new
            ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, 0, 0)
        """, (run_id, executed_at, keywords_used,
              collection_mode, date_from, date_to))


def update_run(run: dict) -> None:
    """Update run record with final stats after batch completes."""
    with get_db() as conn:
        conn.execute("""
            UPDATE runs SET
                source_arxiv_raw = :source_arxiv_raw,
                source_s2_raw    = :source_s2_raw,
                source_oa_raw    = :source_oa_raw,
                source_arxiv_new = :source_arxiv_new,
                source_s2_new    = :source_s2_new,
                source_oa_new    = :source_oa_new,
                total_new        = :total_new,
                completed_at     = :completed_at
            WHERE run_id = :run_id
        """, run)


def insert_run(run: dict) -> None:
    with get_db() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO runs (
                run_id, executed_at, keywords_used,
                collection_mode, date_from, date_to,
                source_arxiv_raw, source_s2_raw, source_oa_raw,
                source_arxiv_new, source_s2_new, source_oa_new,
                total_new, completed_at
            ) VALUES (
                :run_id, :executed_at, :keywords_used,
                :collection_mode, :date_from, :date_to,
                :source_arxiv_raw, :source_s2_raw, :source_oa_raw,
                :source_arxiv_new, :source_s2_new, :source_oa_new,
                :total_new, :completed_at
            )
        """, run)


def get_run_history(limit: int = 20) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM runs ORDER BY executed_at DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ── papers CRUD ───────────────────────────────────────────────

def upsert_paper(paper: dict,
                  conn:  sqlite3.Connection) -> bool:
    """
    Insert paper if new (checked by doi/arxiv_id).
    If exists: update missing fields + citation_count max.
    Returns True if newly inserted.
    """
    doi      = paper.get("doi")
    arxiv_id = paper.get("arxiv_id")
    now      = datetime.now(timezone.utc).isoformat()

    # Check existing by doi first, then arxiv_id
    existing = None
    if doi:
        existing = conn.execute(
            "SELECT doi, arxiv_id FROM papers "
            "WHERE doi = ? LIMIT 1",
            (doi,)
        ).fetchone()
    if not existing and arxiv_id:
        existing = conn.execute(
            "SELECT doi, arxiv_id FROM papers "
            "WHERE arxiv_id = ? LIMIT 1",
            (arxiv_id,)
        ).fetchone()

    if existing:
        # Update only missing fields, take max citation count
        conn.execute("""
            UPDATE papers SET
                updated_at     = ?,
                citation_count = MAX(citation_count, ?),
                source_count   = MAX(source_count, ?),
                abstract       = COALESCE(abstract, ?),
                pdf_url        = COALESCE(pdf_url, ?),
                doi            = COALESCE(doi, ?),
                arxiv_id       = COALESCE(arxiv_id, ?),
                first_author   = COALESCE(first_author, ?),
                source_hits    = ?
            WHERE (doi = ? OR arxiv_id = ?)
        """, (
            now,
            paper.get("citation_count", 0),
            paper.get("source_count", 1),
            paper.get("abstract"),
            paper.get("pdf_url"),
            doi, arxiv_id,
            paper.get("first_author"),
            paper.get("source_hits", "[]"),
            doi, arxiv_id,
        ))
        return False

    conn.execute("""
        INSERT INTO papers (
            doi, arxiv_id, title, abstract, year, date,
            first_author, authors_raw,
            url, pdf_url,
            source, source_count, source_hits,
            categories_raw, journal, paper_type,
            citation_count, run_id, created_at, updated_at
        ) VALUES (
            :doi, :arxiv_id, :title, :abstract, :year, :date,
            :first_author, :authors_raw,
            :url, :pdf_url,
            :source, :source_count, :source_hits,
            :categories_raw, :journal, :paper_type,
            :citation_count, :run_id, :created_at, :updated_at
        )
    """, {**paper, "created_at": now, "updated_at": now})
    return True


def get_paper_count() -> int:
    with get_db() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM papers"
        ).fetchone()[0]


# ── authors CRUD ──────────────────────────────────────────────

def upsert_author(name: str,
                   conn: sqlite3.Connection) -> int:
    import re
    normalized = re.sub(r"\s+", " ", name.lower().strip())
    existing   = conn.execute(
        "SELECT author_id FROM authors WHERE normalized_name = ?",
        (normalized,)
    ).fetchone()
    if existing:
        return existing[0]
    cursor = conn.execute(
        "INSERT INTO authors (name, normalized_name) VALUES (?, ?)",
        (name.strip(), normalized)
    )
    return cursor.lastrowid


def insert_paper_authors(doi:      "str | None",
                          arxiv_id: "str | None",
                          authors:  list[str],
                          conn:     sqlite3.Connection) -> None:
    for position, name in enumerate(authors):
        if not name.strip():
            continue
        author_id = upsert_author(name, conn)
        conn.execute("""
            INSERT OR IGNORE INTO paper_authors
                (doi, arxiv_id, author_id, author_position)
            VALUES (?, ?, ?, ?)
        """, (doi, arxiv_id, author_id, position))


# ── categories CRUD ───────────────────────────────────────────

def upsert_category(name:        str,
                     source_type: str,
                     conn:        sqlite3.Connection) -> int:
    existing = conn.execute(
        "SELECT category_id FROM categories WHERE name = ?",
        (name,)
    ).fetchone()
    if existing:
        return existing[0]
    cursor = conn.execute(
        "INSERT INTO categories (name, source_type) VALUES (?, ?)",
        (name.strip(), source_type)
    )
    return cursor.lastrowid


def insert_paper_categories(doi:         "str | None",
                              arxiv_id:   "str | None",
                              categories: list[str],
                              source_type: str,
                              conn:        sqlite3.Connection) -> None:
    for cat in categories:
        if not cat.strip():
            continue
        cat_id = upsert_category(cat, source_type, conn)
        conn.execute("""
            INSERT OR IGNORE INTO paper_categories
                (doi, arxiv_id, category_id)
            VALUES (?, ?, ?)
        """, (doi, arxiv_id, cat_id))
