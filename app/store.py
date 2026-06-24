"""
PaperFeed v2 — Per-source store orchestrator

Coordinates:
  1. Load DB key sets
  2. Dedup against DB
  3. Store unique papers (papers + authors + categories)
"""

import json
from datetime import datetime, timezone

from app.normalizer import RawPaper
from app.deduplicator import dedup_against_db
from app.database import (
    get_all_doi_set,
    get_all_arxiv_id_set,
    upsert_paper,
    insert_paper_authors,
    insert_paper_categories,
)


def store_source_papers(
    papers:        list[RawPaper],
    run_id:        str,
    keywords_used: str,
    source_name:   str,
    conn           # sqlite3.Connection
) -> dict:
    """
    Full pipeline for one source:
      load DB keys → dedup → store unique → return stats

    Args:
        papers:        Normalized RawPaper list from one source
        run_id:        Current run UUID
        keywords_used: Comma-joined search keywords
        source_name:   "arxiv"|"semantic_scholar"|"openalex"
        conn:          Active SQLite connection (shared per batch)

    Returns:
        stats dict with total/unique/duplicate counts
    """
    if not papers:
        return {
            "total":        0,
            "unique":       0,
            "duplicates":   0,
            "dup_by_doi":   0,
            "dup_by_arxiv": 0,
            "dup_in_batch": 0,
        }

    # ── Step 1: Load DB key sets into memory ──────────────
    existing_dois      = get_all_doi_set(conn)
    existing_arxiv_ids = get_all_arxiv_id_set(conn)

    # ── Step 2: Dedup against DB ──────────────────────────
    unique_papers, stats = dedup_against_db(
        papers             = papers,
        existing_dois      = existing_dois,
        existing_arxiv_ids = existing_arxiv_ids,
        source_name        = source_name,
    )

    if not unique_papers:
        return stats

    # ── Step 3: Store unique papers in transaction ─────────
    now = datetime.now(timezone.utc).isoformat()

    try:
        conn.execute("BEGIN")

        skipped = 0
        for paper in unique_papers:
            p = (paper.__dict__
                 if hasattr(paper, "__dict__") else paper)

            # Skip papers with no identifier at all (CHECK constraint)
            if not p.get("doi") and not p.get("arxiv_id"):
                skipped += 1
                continue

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
                "source":         p.get("source", source_name),
                "source_count":   len(
                                      p.get("source_hits",
                                            [source_name])
                                  ),
                "source_hits":    json.dumps(
                                      p.get("source_hits",
                                            [source_name]),
                                      ensure_ascii=False
                                  ),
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

            insert_paper_authors(
                doi, arxiv_id,
                p.get("authors", []),
                conn,
            )
            insert_paper_categories(
                doi, arxiv_id,
                p.get("categories", []),
                source_name,
                conn,
            )

        conn.commit()

    except Exception as e:
        conn.rollback()
        print(f"[store:{source_name}] 오류: {e}")
        raise

    stored = len(unique_papers) - skipped
    print(
        f"[store:{source_name}] "
        f"{stored}개 저장 완료"
        + (f" (식별자 없음 {skipped}개 스킵)" if skipped else "")
    )
    return stats
