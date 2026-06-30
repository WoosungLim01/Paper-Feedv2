"""
PaperFeed v2 — DB store layer

Receives already-deduped papers from InMemoryStore and writes to SQLite.
Deduplication is NOT performed here — caller guarantees uniqueness.
"""

import json
from datetime import datetime, timezone

from app.normalizer import RawPaper
from app.database import (
    upsert_paper,
    insert_paper_authors,
    insert_paper_categories,
)


def store_papers(
    papers:        list[RawPaper],
    run_id:        str,
    keywords_used: str,
    conn,                           # sqlite3.Connection
) -> int:
    """
    Write deduped papers to DB in a single transaction.

    Args:
        papers:        Unique papers from InMemoryStore.get_unique_vs_db()
        run_id:        Current run UUID
        keywords_used: Comma-joined search keywords
        conn:          Active SQLite connection

    Returns:
        Number of papers actually stored (excludes identifier-less skips)
    """
    if not papers:
        return 0

    now     = datetime.now(timezone.utc).isoformat()
    skipped = 0

    try:
        conn.execute("BEGIN")

        for paper in papers:
            p = paper.__dict__ if hasattr(paper, "__dict__") else paper

            # Skip papers with no identifier (CHECK constraint)
            if not p.get("doi") and not p.get("arxiv_id"):
                skipped += 1
                continue

            source_hits = p.get("source_hits", [p.get("source", "")])

            record = {
                "doi":            p.get("doi"),
                "arxiv_id":       p.get("arxiv_id"),
                "title":          p.get("title", ""),
                "abstract":       p.get("abstract"),
                "year":           p.get("year"),
                "date":           p.get("date"),
                "first_author":   p.get("first_author"),
                "authors_raw":    json.dumps(
                                      p.get("authors", []),
                                      ensure_ascii=False
                                  ),
                "url":            p.get("url"),
                "pdf_url":        p.get("pdf_url"),
                "source":         p.get("source", ""),
                "source_count":   len(source_hits),
                "source_hits":    json.dumps(source_hits, ensure_ascii=False),
                "categories_raw": json.dumps(
                                      p.get("categories", []),
                                      ensure_ascii=False
                                  ),
                "journal":        p.get("journal"),
                "paper_type":     p.get("paper_type"),
                "citation_count": p.get("citation_count", 0),
                "run_id":         run_id,
                "created_at":     now,
                "updated_at":     now,
            }

            upsert_paper(record, conn)

            doi      = p.get("doi")
            arxiv_id = p.get("arxiv_id")
            insert_paper_authors(doi, arxiv_id, p.get("authors", []), conn)
            insert_paper_categories(
                doi, arxiv_id,
                p.get("categories", []),
                p.get("source", ""),
                conn,
            )

        conn.commit()

    except Exception as e:
        conn.rollback()
        print(f"[store] error: {e}")
        raise

    stored = len(papers) - skipped
    print(
        f"[store] {stored} papers stored"
        + (f" ({skipped} skipped — no identifier)" if skipped else "")
    )
    return stored
