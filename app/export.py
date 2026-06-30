"""
PaperFeed v2 — DB → site/data/ JSON exporter
Run after data collection to make the frontend readable.

Usage:
  python -m app.export
"""

import json
import os
from datetime import datetime, timezone

from app.config import DATA_DIR
from app.database import get_connection, DB_PATH

SITE_DATA = os.path.join("site", "data")


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"  → {path} ({len(data) if isinstance(data, list) else ''})")


def export_all() -> None:
    print(f"[export] DB: {DB_PATH}")

    conn = get_connection()

    # ── papers ────────────────────────────────────────────────
    rows = conn.execute("""
        SELECT
            doi, arxiv_id, title, abstract, year, date,
            first_author, authors_raw,
            url, pdf_url,
            source, source_count, source_hits,
            categories_raw, journal, paper_type,
            citation_count, run_id, created_at
        FROM papers
        ORDER BY date DESC, created_at DESC
    """).fetchall()

    papers = []
    for r in rows:
        try:
            authors = json.loads(r["authors_raw"] or "[]")
        except Exception:
            authors = []
        try:
            source_hits = json.loads(r["source_hits"] or "[]")
        except Exception:
            source_hits = [r["source"]] if r["source"] else []
        try:
            categories = json.loads(r["categories_raw"] or "[]")
        except Exception:
            categories = []

        papers.append({
            "doi":            r["doi"],
            "arxiv_id":       r["arxiv_id"],
            "title":          r["title"],
            "abstract":       r["abstract"],
            "year":           r["year"],
            "date":           r["date"],
            "first_author":   r["first_author"],
            "authors":        authors,
            "url":            r["url"],
            "pdf_url":        r["pdf_url"],
            "source":         r["source"],
            "source_count":   r["source_count"],
            "source_hits":    source_hits,
            "categories":     categories,
            "journal":        r["journal"],
            "paper_type":     r["paper_type"],
            "citation_count": r["citation_count"],
            "run_id":         r["run_id"],
            "created_at":     r["created_at"],
        })

    write_json(os.path.join(SITE_DATA, "papers.json"), papers)

    # ── run_history ───────────────────────────────────────────
    rows = conn.execute("""
        SELECT * FROM runs ORDER BY executed_at DESC
    """).fetchall()
    history = [dict(r) for r in rows]
    write_json(os.path.join(SITE_DATA, "run_history.json"), history)

    # ── survey_config ─────────────────────────────────────────
    cfg_path = os.path.join(DATA_DIR, "survey_config.json")
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        write_json(os.path.join(SITE_DATA, "survey_config.json"), cfg)

    # ── system_status ─────────────────────────────────────────
    last_run = history[0]["completed_at"] if history else None
    write_json(os.path.join(SITE_DATA, "system_status.json"), {
        "status":   "idle",
        "last_run": last_run,
        "total_papers": len(papers),
        "exported_at": datetime.now(timezone.utc).isoformat(),
    })

    # ── stats summary ─────────────────────────────────────────
    src_counts = {}
    year_counts = {}
    type_counts = {}
    for p in papers:
        src = p["source"]
        src_counts[src] = src_counts.get(src, 0) + 1
        yr = str(p["year"]) if p["year"] else "unknown"
        year_counts[yr] = year_counts.get(yr, 0) + 1
        pt = p["paper_type"] or "unknown"
        type_counts[pt] = type_counts.get(pt, 0) + 1

    conn.close()

    print(f"\n[export] Complete")
    print(f"  Papers: {len(papers)}")
    print(f"  Run records: {len(history)}")
    for src, cnt in sorted(src_counts.items(), key=lambda x: -x[1]):
        print(f"  {src}: {cnt}")


if __name__ == "__main__":
    export_all()
