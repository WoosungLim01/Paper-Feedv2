"""
PaperFeed v2 — Async API fetcher
Three sources: arXiv, Semantic Scholar, OpenAlex
Sequential per-source (for DB-aware incremental dedup).
"""

import asyncio
import os
import feedparser
import httpx
from datetime import date, timedelta
from dateutil.relativedelta import relativedelta

from app.config import SurveyConfig, REQUEST_TIMEOUT
from app.normalizer import (
    RawPaper,
    normalize_arxiv,
    normalize_s2,
    normalize_openalex,
)


def _in_range(date_str: str | None,
              date_from: str,
              date_to:   str) -> bool:
    """Check if YYYY-MM-DD string is within [date_from, date_to]."""
    if not date_str:
        return False
    return date_from <= date_str[:10] <= date_to


# ── Query builders ────────────────────────────────────────────

def build_arxiv_query(config: SurveyConfig,
                       date_from: str,
                       date_to:   str) -> str:
    """
    Combine search_keywords with ti: OR abs: Boolean OR.
    Add CS category filter.
    Add submittedDate range directly in query string.

    Example output:
    (
      (ti:explainable AI OR abs:explainable AI) OR
      (ti:XAI OR abs:XAI) OR ...
    )
    AND (cat:cs.AI OR cat:cs.LG OR ...)
    AND submittedDate:[202301010000 TO 202306302359]
    """
    kw_parts = []
    for kw in config.search_keywords:
        # Multi-word keywords must be quoted in arXiv API
        quoted = f'"{kw}"' if " " in kw else kw
        kw_parts.append(f"(ti:{quoted} OR abs:{quoted})")
    keyword_query = " OR ".join(kw_parts)

    cat_query = (
        "(cat:cs.AI OR cat:cs.LG OR cat:cs.CL "
        "OR cat:cs.NE OR cat:cs.CV OR cat:cs.IR)"
    )

    df = date_from.replace("-", "")
    dt = date_to.replace("-", "")
    date_query = f"submittedDate:[{df}0000 TO {dt}2359]"

    return f"({keyword_query}) AND {cat_query} AND {date_query}"


def build_s2_query_list(config: SurveyConfig,
                         date_from: str,
                         date_to:   str) -> list[dict]:
    """
    S2 does not support Boolean in query parameter.
    One params dict per search_keyword.
    Date: year param only (month/day filtered in Python).
    """
    year_from = date_from[:4]
    year_to   = date_to[:4]
    year_str  = (year_from if year_from == year_to
                 else f"{year_from}-{year_to}")

    return [
        {
            "query":            kw,
            "fields":           (
                "paperId,title,abstract,year,publicationDate,"
                "authors,url,externalIds,citationCount,"
                "publicationTypes,openAccessPdf,journal"
            ),
            "year":             year_str,
            "publicationTypes": "JournalArticle,Conference",
            "fieldsOfStudy":    "Computer Science",
            "limit":            100,
            "offset":           0,
        }
        for kw in config.search_keywords
    ]


def build_openalex_params(config: SurveyConfig,
                           date_from: str,
                           date_to:   str) -> dict:
    """
    Combine search_keywords with OR using quoted phrases.
    Exact date range via from/to_publication_date filter.
    Cursor-based pagination starting with *.
    has_abstract:true — skip papers with no abstract.
    language:en — English only.
    is_retracted:false — exclude retracted papers.
    primary_topic.field.id:17 — Computer Science field only.
      OpenAlex Topics hierarchy: Domain > Field > Subfield > Topic
      Field ID 17 = Computer Science
      (covers cs.AI, cs.LG, NLP, CV, systems, etc.)

    Note: OpenAlex type OR syntax uses pipe within same filter key.
    """
    keyword_search = " OR ".join(
        f'"{kw}"' for kw in config.search_keywords
    )
    return {
        "search":   keyword_search,
        "filter":   (
            f"from_publication_date:{date_from},"
            f"to_publication_date:{date_to},"
            "primary_topic.field.id:17,"
            "has_abstract:true,"
            "language:en,"
            "type:article|preprint,"
            "is_retracted:false"
        ),
        "sort":     "publication_date:desc",
        "per_page": 200,
        "cursor":   "*",
        "select":   (
            "id,title,authorships,publication_year,"
            "publication_date,abstract_inverted_index,"
            "primary_location,doi,ids,cited_by_count,"
            "type,open_access,topics"
        ),
    }


# ── Fetch functions ───────────────────────────────────────────

async def fetch_arxiv(config: SurveyConfig,
                       date_from: str,
                       date_to:   str) -> list[RawPaper]:
    """
    Single API call with combined Boolean query + submittedDate range.
    max_results=2000 (arXiv max per call).
    Parse XML with feedparser.
    Filter results to [date_from, date_to] by published date.
    Rate limit: sleep 3s after call (arXiv polite pool requirement).
    """
    query  = build_arxiv_query(config, date_from, date_to)
    params = {
        "search_query": query,
        "sortBy":       "submittedDate",
        "sortOrder":    "descending",
        "start":        0,
        "max_results":  2000,
    }

    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
        ) as client:
            resp = await client.get(
                "https://export.arxiv.org/api/query",
                params=params
            )
        feed    = feedparser.parse(resp.text)
        entries = feed.entries
    except Exception as e:
        print(f"[arXiv] 오류: {e}")
        return []

    papers: list[RawPaper] = []
    for entry in entries:
        # feedparser returns AttributeDict — convert to plain dict
        entry_dict = {
            k: v for k, v in entry.items()
        }
        paper = normalize_arxiv(entry_dict)
        if paper is None:
            continue
        if _in_range(paper.date, date_from, date_to):
            papers.append(paper)

    await asyncio.sleep(3)
    print(f"[arXiv] {date_from}~{date_to} → {len(papers)}개")
    return papers


async def fetch_semantic_scholar(config: SurveyConfig,
                                  date_from: str,
                                  date_to:   str) -> list[RawPaper]:
    """
    One API call per search_keyword (S2 no Boolean support).
    Python-level date filter on publicationDate field.
    API key from env S2_API_KEY or SEMANTIC_SCHOLAR_API_KEY.
    Rate limit: sleep 1.5s between keyword calls.
    429 handling: sleep 60s and retry once.
    """
    api_key = os.getenv(
        "S2_API_KEY",
        os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")
    )
    headers    = {"x-api-key": api_key} if api_key else {}
    queries    = build_s2_query_list(config, date_from, date_to)
    all_papers: list[RawPaper] = []

    async with httpx.AsyncClient(
        headers=headers, timeout=REQUEST_TIMEOUT
    ) as client:
        for params in queries:
            kw = params["query"]
            try:
                resp = await client.get(
                    "https://api.semanticscholar.org"
                    "/graph/v1/paper/search",
                    params=params
                )
                if resp.status_code == 429:
                    print(f"[S2] Rate limit → 60초 대기 ({kw})")
                    await asyncio.sleep(60)
                    resp = await client.get(
                        "https://api.semanticscholar.org"
                        "/graph/v1/paper/search",
                        params=params
                    )
                if resp.status_code != 200:
                    print(f"[S2] 오류 {resp.status_code} ({kw})")
                    await asyncio.sleep(1.5)
                    continue

                data       = resp.json()
                raw_papers = data.get("data", [])

            except Exception as e:
                print(f"[S2] 오류 ({kw}): {e}")
                await asyncio.sleep(1.5)
                continue

            for p in raw_papers:
                paper = normalize_s2(p)
                if paper is None:
                    continue
                # S2 year param filters to year level only;
                # apply month/day filter in Python
                if paper.date:
                    if _in_range(paper.date, date_from, date_to):
                        all_papers.append(paper)
                elif paper.year:
                    y_from = int(date_from[:4])
                    y_to   = int(date_to[:4])
                    # Strict year-level check: only include if
                    # the year fully fits within the range
                    if y_from <= paper.year <= y_to:
                        all_papers.append(paper)

            print(f"[S2] '{kw}' 완료")
            await asyncio.sleep(1.5)

    print(f"[S2] {date_from}~{date_to} 총 → {len(all_papers)}개")
    return all_papers


async def fetch_openalex(config: SurveyConfig,
                          date_from: str,
                          date_to:   str) -> list[RawPaper]:
    """
    Single query combining all keywords with OR.
    Exact date range via from/to_publication_date filter (API level).
    Cursor-based pagination until no next_cursor.
    Polite pool: User-Agent with email.
    Rate limit:
      - sleep 2s between cursor pages (up from 1s)
      - 429 handling: read Retry-After header, sleep, retry up to MAX_RETRIES
      - give up batch after MAX_RETRIES consecutive 429s
    """
    MAX_RETRIES = 3
    PAGE_SLEEP  = 2   # seconds between cursor pages

    email   = os.getenv("USER_EMAIL", "paperfeed@example.com")
    headers = {
        "User-Agent": f"PaperFeed/2.0 (mailto:{email})"
    }
    params      = build_openalex_params(config, date_from, date_to)
    all_papers: list[RawPaper] = []
    page_count  = 0

    async with httpx.AsyncClient(
        headers=headers, timeout=REQUEST_TIMEOUT
    ) as client:
        while True:
            # ── Request with 429 retry ────────────────────
            resp = None
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    resp = await client.get(
                        "https://api.openalex.org/works",
                        params=params
                    )
                except Exception as e:
                    print(f"[OA] 요청 오류: {e}")
                    break

                if resp.status_code == 200:
                    break
                elif resp.status_code == 429:
                    wait = int(resp.headers.get("Retry-After", 60))
                    wait = min(wait, 300)  # cap at 5 min
                    print(
                        f"[OA] 429 rate-limit → "
                        f"{wait}초 대기 후 재시도 "
                        f"({attempt}/{MAX_RETRIES})"
                    )
                    await asyncio.sleep(wait)
                else:
                    print(f"[OA] 오류 {resp.status_code}")
                    break
            else:
                # all retries exhausted
                print(f"[OA] {MAX_RETRIES}회 재시도 실패 → 배치 중단")
                break

            if resp is None or resp.status_code != 200:
                break

            # ── Parse results ─────────────────────────────
            try:
                data        = resp.json()
                works       = data.get("results", [])
                next_cursor = data.get("meta", {}).get("next_cursor")
            except Exception as e:
                print(f"[OA] JSON 파싱 오류: {e}")
                break

            if not works:
                break

            for w in works:
                paper = normalize_openalex(w)
                if paper:
                    all_papers.append(paper)

            page_count += 1
            print(
                f"[OA] 페이지 {page_count} → "
                f"누적 {len(all_papers)}개",
                end="\r"
            )

            if not next_cursor:
                break

            params = dict(params)
            params["cursor"] = next_cursor
            await asyncio.sleep(PAGE_SLEEP)

    print(
        f"[OA] {date_from}~{date_to} → "
        f"{len(all_papers)}개 ({page_count}페이지)"
    )
    return all_papers
