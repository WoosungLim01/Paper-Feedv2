"""
PaperFeed v2 — In-memory cross-source deduplication store

Hybrid pipeline:
  Phase 1  fetch arXiv → S2 → OA(streaming) into InMemoryStore
             - O(1) cross-source dedup via doi/arxiv_id hash dicts
             - source_hits merged when same paper found in multiple sources
  Phase 2  single DB key-set load → filter in-memory vs DB
  Phase 3  store only truly new papers
"""

import re
from app.normalizer import RawPaper


def normalize_title(title: str) -> str:
    """Lowercase, remove punctuation, collapse whitespace."""
    return re.sub(
        r"\s+", " ",
        re.sub(r"[^a-z0-9 ]", "", title.lower())
    ).strip()


class InMemoryStore:
    """
    Cross-source in-memory dedup store for one batch run.

    Internal structure:
      _doi_idx   : doi   → index in _papers   (O(1) lookup)
      _arxiv_idx : arxiv_id → index in _papers (O(1) lookup)
      _papers    : ordered list of unique RawPaper objects

    Dedup priority (mirrors DB schema):
      1. DOI exact match
      2. arXiv ID exact match

    On duplicate:
      - source_hits merged into existing paper
      - missing fields (doi, arxiv_id, abstract, pdf_url) filled in
    """

    def __init__(self):
        self._doi_idx:   dict[str, int]  = {}
        self._arxiv_idx: dict[str, int]  = {}
        self._papers:    list[RawPaper]  = []

        # Per-source counters
        self._raw:       dict[str, int]  = {
            "arxiv": 0, "semantic_scholar": 0, "openalex": 0
        }
        self._cross_dup: dict[str, int]  = {
            "arxiv": 0, "semantic_scholar": 0, "openalex": 0
        }

    # ── Public API ────────────────────────────────────────────────────────

    def add_or_merge(self, paper: RawPaper) -> bool:
        """
        Add paper or merge into existing if duplicate.

        Returns:
          True  — paper is new, added to store
          False — duplicate found, source_hits merged into existing
        """
        src = paper.source
        if src in self._raw:
            self._raw[src] += 1

        idx = self._find(paper)

        if idx is not None:
            self._merge(idx, paper)
            if src in self._cross_dup:
                self._cross_dup[src] += 1
            return False

        # New paper — add to store
        new_idx = len(self._papers)
        self._papers.append(paper)
        if paper.doi:
            self._doi_idx[paper.doi] = new_idx
        if paper.arxiv_id:
            self._arxiv_idx[paper.arxiv_id] = new_idx
        return True

    def get_unique_vs_db(
        self,
        db_doi_set:      set[str],
        db_arxiv_id_set: set[str],
    ) -> list[RawPaper]:
        """
        Filter in-memory papers against DB key sets.
        Single O(n+m) pass — DB key sets loaded once by caller.

        Returns only papers not already in DB.
        """
        unique = []
        for paper in self._papers:
            if paper.doi      and paper.doi      in db_doi_set:
                continue
            if paper.arxiv_id and paper.arxiv_id in db_arxiv_id_set:
                continue
            unique.append(paper)
        return unique

    def raw_count(self, source: str) -> int:
        return self._raw.get(source, 0)

    def cross_dup_count(self, source: str) -> int:
        return self._cross_dup.get(source, 0)

    @property
    def total(self) -> int:
        return len(self._papers)

    # ── Internal ──────────────────────────────────────────────────────────

    def _find(self, paper: RawPaper) -> "int | None":
        """Return index of existing paper matching by DOI or arXiv ID."""
        if paper.doi and paper.doi in self._doi_idx:
            return self._doi_idx[paper.doi]
        if paper.arxiv_id and paper.arxiv_id in self._arxiv_idx:
            return self._arxiv_idx[paper.arxiv_id]
        return None

    def _merge(self, idx: int, incoming: RawPaper) -> None:
        """Merge incoming paper into existing at idx."""
        existing = self._papers[idx]

        # Merge source_hits
        for src in incoming.source_hits:
            if src not in existing.source_hits:
                existing.source_hits.append(src)
        existing.source_count = len(existing.source_hits)

        # Fill missing identifiers — update index too
        if not existing.doi and incoming.doi:
            existing.doi = incoming.doi
            self._doi_idx[incoming.doi] = idx
        if not existing.arxiv_id and incoming.arxiv_id:
            existing.arxiv_id = incoming.arxiv_id
            self._arxiv_idx[incoming.arxiv_id] = idx

        # Fill missing content fields
        if not existing.abstract and incoming.abstract:
            existing.abstract = incoming.abstract
        if not existing.pdf_url and incoming.pdf_url:
            existing.pdf_url = incoming.pdf_url
        if not existing.citation_count and incoming.citation_count:
            existing.citation_count = incoming.citation_count
