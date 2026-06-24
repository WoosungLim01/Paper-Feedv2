"""
PaperFeed v2 — Output normalization
Converts raw API responses from each source into unified RawPaper.

RawPaper is the single normalized format used throughout the pipeline.
All three sources produce identical RawPaper instances.
"""

import re
from dataclasses import dataclass, field
from typing import List


@dataclass
class RawPaper:
    # ── Keys (PK candidates) ──────────────────────────────
    doi:            str | None    # "10.1234/example" no URL prefix
    arxiv_id:       str | None    # "2506.01234" no version, no URL

    # ── Core content ──────────────────────────────────────
    title:          str
    abstract:       str | None
    year:           int | None
    date:           str | None    # "YYYY-MM-DD" unified format

    # ── Authors ───────────────────────────────────────────
    authors:        List[str]     # ["Name1", "Name2"] names only
    first_author:   str | None    # authors[0] or None

    # ── URLs ──────────────────────────────────────────────
    url:            str | None    # landing page
    pdf_url:        str | None    # direct PDF link

    # ── Source tracking ───────────────────────────────────
    source:         str           # "arxiv"|"semantic_scholar"|"openalex"
    source_hits:    List[str]     # filled/merged after dedup

    # ── Classification ────────────────────────────────────
    categories:     List[str]     # arXiv: ["cs.AI"] OA: ["XAI"]
    journal:        str | None    # journal/venue name
    paper_type:     str | None    # "article"|"preprint"|"conference"

    # ── Metrics ───────────────────────────────────────────
    citation_count: int           # default 0 (arXiv has none)


def _strip_doi(raw: str | None) -> str | None:
    """Remove URL prefix from DOI."""
    if not raw:
        return None
    return raw.replace("https://doi.org/", "").strip()


def _strip_arxiv_id(raw: str | None) -> str | None:
    """
    Extract clean arXiv ID.
    "http://arxiv.org/abs/2506.01234v1" → "2506.01234"
    "https://arxiv.org/abs/2506.01234"  → "2506.01234"
    "2506.01234v2"                       → "2506.01234"
    """
    if not raw:
        return None
    # Strip URL prefix
    if "/abs/" in raw:
        raw = raw.split("/abs/")[-1]
    # Strip version suffix
    raw = re.sub(r"v\d+$", "", raw.strip())
    return raw if raw else None


def _parse_date(raw: str | None) -> tuple[str | None, int | None]:
    """
    Parse date string to (YYYY-MM-DD, year).
    Handles: ISO8601, YYYY-MM-DD, YYYY
    Returns (None, None) on failure.
    """
    if not raw:
        return None, None
    try:
        # ISO8601: "2025-06-10T12:00:00Z"
        if "T" in raw:
            date_part = raw.split("T")[0]
            return date_part, int(date_part[:4])
        # YYYY-MM-DD
        if len(raw) >= 10 and raw[4] == "-":
            return raw[:10], int(raw[:4])
        # YYYY only
        if len(raw) == 4 and raw.isdigit():
            return f"{raw}-01-01", int(raw)
    except (ValueError, IndexError):
        pass
    return None, None


def normalize_arxiv(entry: dict) -> "RawPaper | None":
    """
    Normalize feedparser entry dict from arXiv API.

    ID extraction:
      entry.id = "http://arxiv.org/abs/2506.01234v1"
      → arxiv_id = "2506.01234"

    DOI: entry.get("arxiv_doi") — optional
    Date: entry.published = "2025-06-10T12:00:00Z"
    Authors: entry.authors[].name
    URL: links[rel=alternate].href
    PDF: links[type=application/pdf].href
    Categories: tags[].term (e.g. "cs.AI", "cs.LG")
    Journal: entry.get("arxiv_journal_ref")
    paper_type: always "preprint" for arXiv
    citation_count: always 0 (arXiv does not provide)
    """
    title = (entry.get("title") or "").strip().replace("\n", " ")
    if not title:
        return None

    # ID
    raw_id   = entry.get("id", "")
    arxiv_id = _strip_arxiv_id(raw_id)
    doi      = _strip_doi(entry.get("arxiv_doi"))

    # Date
    date, year = _parse_date(entry.get("published"))

    # Authors
    authors      = [
        a.get("name", "").strip()
        for a in entry.get("authors", [])
        if a.get("name")
    ]
    first_author = authors[0] if authors else None

    # URLs
    url     = None
    pdf_url = None
    for link in entry.get("links", []):
        if link.get("rel") == "alternate":
            url = link.get("href")
        if link.get("type") == "application/pdf":
            pdf_url = link.get("href")

    # Categories
    categories = [
        t.get("term", "")
        for t in entry.get("tags", [])
        if t.get("term")
    ]

    return RawPaper(
        doi            = doi,
        arxiv_id       = arxiv_id,
        title          = title,
        abstract       = (entry.get("summary") or "").strip()
                         .replace("\n", " ") or None,
        year           = year,
        date           = date,
        authors        = authors,
        first_author   = first_author,
        url            = url,
        pdf_url        = pdf_url,
        source         = "arxiv",
        source_hits    = ["arxiv"],
        categories     = categories,
        journal        = entry.get("arxiv_journal_ref"),
        paper_type     = "preprint",
        citation_count = 0,
    )


def normalize_s2(paper: dict) -> "RawPaper | None":
    """
    Normalize Semantic Scholar API response dict.

    externalIds: {DOI, ArXiv, PubMed, MAG, ACL, DBLP}
    publicationTypes: ["JournalArticle"] | ["Conference"] | []
    publicationDate: "YYYY-MM-DD" or None (many nulls)
    year: int or None
    openAccessPdf: {"url": "..."} or None
    """
    title = (paper.get("title") or "").strip()
    if not title:
        return None

    ext      = paper.get("externalIds") or {}
    doi      = _strip_doi(ext.get("DOI"))
    arxiv_id = _strip_arxiv_id(ext.get("ArXiv"))

    # Date: prefer publicationDate, fallback to year
    pub_date   = paper.get("publicationDate")
    year_int   = paper.get("year")
    date, year = _parse_date(pub_date)
    if not date and year_int:
        date = f"{year_int}-01-01"
        year = year_int

    # Authors
    authors      = [
        a.get("name", "").strip()
        for a in (paper.get("authors") or [])
        if a.get("name")
    ]
    first_author = authors[0] if authors else None

    # PDF URL
    oa_pdf  = paper.get("openAccessPdf") or {}
    pdf_url = oa_pdf.get("url")

    # paper_type mapping
    pub_types = paper.get("publicationTypes") or []
    if "JournalArticle" in pub_types:
        paper_type = "article"
    elif "Conference" in pub_types:
        paper_type = "conference"
    else:
        paper_type = "preprint"

    # Journal
    journal_obj = paper.get("journal") or {}
    journal     = journal_obj.get("name")

    return RawPaper(
        doi            = doi,
        arxiv_id       = arxiv_id,
        title          = title,
        abstract       = paper.get("abstract"),
        year           = year,
        date           = date,
        authors        = authors,
        first_author   = first_author,
        url            = paper.get("url"),
        pdf_url        = pdf_url,
        source         = "semantic_scholar",
        source_hits    = ["semantic_scholar"],
        categories     = pub_types,
        journal        = journal,
        paper_type     = paper_type,
        citation_count = paper.get("citationCount") or 0,
    )


def normalize_openalex(work: dict) -> "RawPaper | None":
    """
    Normalize OpenAlex API response dict.

    abstract: stored as abstract_inverted_index (word → [positions])
              must be reconstructed into plain text

    ids: {openalex, doi, arxiv, mag, pmid}
         all in URL format — strip prefixes

    authorships: [{author: {display_name}, institutions: [...]}]
    primary_location: {landing_page_url, pdf_url, source: {display_name}}
    topics: [{display_name, score}]
    type: "article" | "preprint" | "book" | ...
    """
    title = (work.get("title") or "").strip()
    if not title:
        return None

    # IDs
    ids       = work.get("ids") or {}
    doi       = _strip_doi(work.get("doi") or ids.get("doi"))
    raw_arxiv = ids.get("arxiv", "")
    arxiv_id  = _strip_arxiv_id(raw_arxiv)

    # Date
    date, year = _parse_date(work.get("publication_date"))
    if not year:
        year = work.get("publication_year")

    # Abstract reconstruction from inverted index
    inv_index = work.get("abstract_inverted_index")
    abstract  = _reconstruct_abstract(inv_index)

    # Authors
    authorships  = work.get("authorships") or []
    authors      = [
        a.get("author", {}).get("display_name", "").strip()
        for a in authorships
        if a.get("author", {}).get("display_name")
    ]
    first_author = authors[0] if authors else None

    # URLs
    loc     = work.get("primary_location") or {}
    url     = loc.get("landing_page_url")
    pdf_url = loc.get("pdf_url")

    # Categories from topics
    categories = [
        t.get("display_name", "")
        for t in (work.get("topics") or [])
        if t.get("display_name")
    ]

    # Journal
    source_obj = loc.get("source") or {}
    journal    = source_obj.get("display_name")

    # paper_type
    work_type = work.get("type", "")
    if work_type == "article":
        paper_type = "article"
    elif work_type == "preprint":
        paper_type = "preprint"
    else:
        paper_type = "article"

    return RawPaper(
        doi            = doi,
        arxiv_id       = arxiv_id,
        title          = title,
        abstract       = abstract,
        year           = year,
        date           = date,
        authors        = authors,
        first_author   = first_author,
        url            = url,
        pdf_url        = pdf_url,
        source         = "openalex",
        source_hits    = ["openalex"],
        categories     = categories,
        journal        = journal,
        paper_type     = paper_type,
        citation_count = work.get("cited_by_count") or 0,
    )


def _reconstruct_abstract(inv_index: dict | None) -> str | None:
    """
    Reconstruct abstract from OpenAlex inverted index format.
    Format: {"word": [pos1, pos2, ...], ...}
    """
    if not inv_index:
        return None
    positions: dict[int, str] = {}
    for word, pos_list in inv_index.items():
        for pos in pos_list:
            positions[pos] = word
    if not positions:
        return None
    return " ".join(positions[i] for i in sorted(positions))
