"""
PaperFeed v2 — DB-aware incremental deduplication

Strategy:
  1. Load existing doi + arxiv_id sets from DB into memory
     (fast O(1) set lookup, no per-paper DB query)
  2. For each incoming paper:
     a. Check doi vs existing_dois set
     b. Check arxiv_id vs existing_arxiv_ids set
     c. Fallback: normalized title+year vs in-batch seen dict
  3. Return only truly new papers
  4. Update in-memory sets immediately after each unique paper
     so subsequent papers in same batch check against it
"""

import re
from app.normalizer import RawPaper


def normalize_title(title: str) -> str:
    """Lowercase, remove punctuation, collapse whitespace."""
    return re.sub(
        r"\s+", " ",
        re.sub(r"[^a-z0-9 ]", "", title.lower())
    ).strip()


def dedup_against_db(
    papers:             list[RawPaper],
    existing_dois:      set[str],
    existing_arxiv_ids: set[str],
    source_name:        str = ""
) -> tuple[list[RawPaper], dict]:
    """
    Filter papers against DB key sets + in-batch dedup.

    Args:
        papers:             Normalized papers from one source
        existing_dois:      Set of DOIs already in DB (mutable)
        existing_arxiv_ids: Set of arXiv IDs already in DB (mutable)
        source_name:        For logging

    Returns:
        (unique_papers, stats)
        unique_papers: papers not in DB and not duplicated in batch
        stats: detailed duplicate counts

    IMPORTANT:
        existing_dois and existing_arxiv_ids are updated in-place
        as unique papers are identified. This means the sets
        automatically account for papers added earlier in the
        same batch when checking subsequent papers.
    """
    unique:     list[RawPaper]  = []
    seen_title: dict[str, bool] = {}

    stats = {
        "total":        len(papers),
        "unique":       0,
        "duplicates":   0,
        "dup_by_doi":   0,
        "dup_by_arxiv": 0,
        "dup_in_batch": 0,
    }

    for paper in papers:
        is_dup = False

        # ── Priority 1: DOI vs DB ──────────────────────────
        if paper.doi and paper.doi in existing_dois:
            stats["dup_by_doi"] += 1
            is_dup = True

        # ── Priority 2: arXiv ID vs DB ────────────────────
        elif (paper.arxiv_id
              and paper.arxiv_id in existing_arxiv_ids):
            stats["dup_by_arxiv"] += 1
            is_dup = True

        # ── Priority 3: title+year in-batch check ─────────
        if not is_dup:
            title_key = normalize_title(paper.title or "")
            year_str  = str(paper.year or "")
            batch_key = f"{title_key}|{year_str}"

            if batch_key and batch_key in seen_title:
                stats["dup_in_batch"] += 1
                is_dup = True
            elif batch_key:
                seen_title[batch_key] = True

        if is_dup:
            stats["duplicates"] += 1
        else:
            unique.append(paper)
            # Update sets immediately for subsequent papers
            if paper.doi:
                existing_dois.add(paper.doi)
            if paper.arxiv_id:
                existing_arxiv_ids.add(paper.arxiv_id)

    stats["unique"] = len(unique)

    print(
        f"[dedup:{source_name}] "
        f"전체 {stats['total']:>5}개 → "
        f"unique {stats['unique']:>5}개 "
        f"(DOI중복 {stats['dup_by_doi']} "
        f"arXiv중복 {stats['dup_by_arxiv']} "
        f"배치내중복 {stats['dup_in_batch']})"
    )
    return unique, stats
