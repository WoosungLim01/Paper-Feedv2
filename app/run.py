"""
PaperFeed v2 — CLI entrypoint

Pipeline:
  For each 6-month date batch:
    1. fetch arXiv   → dedup vs DB → store unique
    2. fetch S2      → dedup vs DB → store unique
    3. fetch OA      → dedup vs DB → store unique
    4. log batch stats

Usage:
  python -m app.run                     # bulk mode (default)
  python -m app.run --dry-run           # no DB writes
  python -m app.run --batch 1           # run only batch N (1-based)
  python -m app.run --mode incremental  # recent 7 days only
"""

import argparse
import asyncio
import uuid
from datetime import datetime, timezone, timedelta, date

from app.config import load_config, DATA_DIR
from app.database import (
    create_tables,
    get_connection,
    insert_run_placeholder,
    update_run,
    get_paper_count,
)
from app.fetcher import (
    fetch_arxiv,
    fetch_semantic_scholar,
    fetch_openalex,
)
from app.store import store_source_papers


def generate_date_ranges(date_from: str,
                          date_to:   str,
                          months:    int) -> list[tuple[str, str]]:
    """Split date range into N-month batches."""
    from dateutil.relativedelta import relativedelta

    start   = date.fromisoformat(date_from)
    end     = date.fromisoformat(date_to)
    ranges  = []
    current = start

    while current < end:
        next_d     = current + relativedelta(months=months)
        period_end = min(next_d - timedelta(days=1), end)
        ranges.append((current.isoformat(), period_end.isoformat()))
        current = next_d

    return ranges


async def process_batch(
    config:    object,
    date_from: str,
    date_to:   str,
    run_id:    str,
    dry_run:   bool = False,
    source:    str  = "all",
) -> dict:
    """
    Sequential per-source fetch + incremental dedup + store.

    Flow:
      fetch arXiv   → dedup vs DB → store
      fetch S2      → dedup vs DB → store
      fetch OA      → dedup vs DB → store
    """
    batch_stats = {
        "run_id":    run_id,
        "date_from": date_from,
        "date_to":   date_to,
        "arxiv":     {},
        "s2":        {},
        "openalex":  {},
        "total_new": 0,
    }

    conn = get_connection() if not dry_run else None

    try:
        def _store(papers, source_name):
            if not dry_run and papers:
                stats = store_source_papers(
                    papers        = papers,
                    run_id        = run_id,
                    keywords_used = ",".join(config.search_keywords),
                    source_name   = source_name,
                    conn          = conn,
                )
                return stats
            return {
                "unique": len(papers), "duplicates": 0,
                "dup_by_doi": 0, "dup_by_arxiv": 0, "dup_in_batch": 0,
            }

        # ── Source 1: arXiv ───────────────────────────────
        if source in ("all", "arxiv"):
            print(f"\n  [arXiv] 수집 중...")
            arxiv_papers = await fetch_arxiv(config, date_from, date_to)
            batch_stats["arxiv"]["raw"] = len(arxiv_papers)
            stats = _store(arxiv_papers, "arxiv")
            batch_stats["arxiv"].update(stats)
            batch_stats["total_new"] += stats["unique"]
        else:
            batch_stats["arxiv"] = {
                "raw": 0, "unique": 0, "duplicates": 0,
                "dup_by_doi": 0, "dup_by_arxiv": 0, "dup_in_batch": 0,
            }

        # ── Source 2: Semantic Scholar ────────────────────
        if source in ("all", "s2"):
            print(f"\n  [S2] 수집 중...")
            s2_papers = await fetch_semantic_scholar(config, date_from, date_to)
            batch_stats["s2"]["raw"] = len(s2_papers)
            stats = _store(s2_papers, "semantic_scholar")
            batch_stats["s2"].update(stats)
            batch_stats["total_new"] += stats["unique"]
        else:
            batch_stats["s2"] = {
                "raw": 0, "unique": 0, "duplicates": 0,
                "dup_by_doi": 0, "dup_by_arxiv": 0, "dup_in_batch": 0,
            }

        # ── Source 3: OpenAlex ────────────────────────────
        if source in ("all", "oa"):
            print(f"\n  [OA] 수집 중...")
            oa_papers = await fetch_openalex(config, date_from, date_to)
            batch_stats["openalex"]["raw"] = len(oa_papers)
            stats = _store(oa_papers, "openalex")
            batch_stats["openalex"].update(stats)
            batch_stats["total_new"] += stats["unique"]
        else:
            batch_stats["openalex"] = {
                "raw": 0, "unique": 0, "duplicates": 0,
                "dup_by_doi": 0, "dup_by_arxiv": 0, "dup_in_batch": 0,
            }

    finally:
        if conn:
            conn.close()

    return batch_stats


async def main():
    parser = argparse.ArgumentParser(
        description="PaperFeed v2 — Paper collection pipeline"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and dedup but do not write to DB",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=None,
        help="Run only batch N (1-based). Default: all batches",
    )
    parser.add_argument(
        "--mode",
        choices=["bulk", "incremental"],
        default=None,
        help="Override collection_mode in survey_config.json",
    )
    parser.add_argument(
        "--source",
        choices=["all", "arxiv", "s2", "oa"],
        default="all",
        help="소스 선택: all(기본) / arxiv / s2 / oa",
    )
    args = parser.parse_args()

    # ── Init ──────────────────────────────────────────────
    config = load_config(DATA_DIR)
    mode   = args.mode or config.collection_mode

    print("=" * 52)
    print("  PaperFeed v2 — Paper Collection Pipeline")
    print("=" * 52)
    print(f"  Topic   : {config.topic_overview}")
    print(f"  Mode    : {mode}")
    print(f"  Source  : {args.source}")
    print(f"  Keywords: {', '.join(config.search_keywords)}")
    print(f"  Dry run : {args.dry_run}")
    print("=" * 52)

    if not args.dry_run:
        create_tables()
        print(f"  DB init : OK")

    # ── Date ranges ───────────────────────────────────────
    if mode == "bulk":
        date_ranges = generate_date_ranges(
            config.bulk_date_from,
            config.bulk_date_to,
            config.bulk_interval_months,
        )
    else:
        # incremental: last 7 days
        today     = date.today()
        date_from = (today - timedelta(days=7)).isoformat()
        date_to   = today.isoformat()
        date_ranges = [(date_from, date_to)]

    # Filter to specific batch if requested
    if args.batch is not None:
        if 1 <= args.batch <= len(date_ranges):
            date_ranges = [date_ranges[args.batch - 1]]
            print(f"  Batch   : {args.batch} only")
        else:
            print(
                f"  ERROR: batch {args.batch} out of range "
                f"(1~{len(date_ranges)})"
            )
            return

    print(f"  Batches : {len(date_ranges)}")
    print()

    # ── Run batches ───────────────────────────────────────
    total = {
        "raw_arxiv":  0,
        "raw_s2":     0,
        "raw_oa":     0,
        "new_arxiv":  0,
        "new_s2":     0,
        "new_oa":     0,
        "total_new":  0,
    }

    for i, (date_from, date_to) in enumerate(date_ranges):
        run_id = uuid.uuid4().hex

        print(f"{'─'*52}")
        print(
            f"  배치 {i+1}/{len(date_ranges)} "
            f"| {date_from} ~ {date_to}"
        )
        print(f"{'─'*52}")

        # Insert placeholder run BEFORE batch (papers FK requires it)
        executed_at = datetime.now(timezone.utc).isoformat()
        if not args.dry_run:
            insert_run_placeholder(
                run_id          = run_id,
                executed_at     = executed_at,
                keywords_used   = ",".join(config.search_keywords),
                collection_mode = mode,
                date_from       = date_from,
                date_to         = date_to,
            )

        batch = await process_batch(
            config    = config,
            date_from = date_from,
            date_to   = date_to,
            run_id    = run_id,
            dry_run   = args.dry_run,
            source    = args.source,
        )

        # Accumulate totals
        total["raw_arxiv"] += batch["arxiv"].get("raw",    0)
        total["raw_s2"]    += batch["s2"].get("raw",       0)
        total["raw_oa"]    += batch["openalex"].get("raw", 0)
        total["new_arxiv"] += batch["arxiv"].get("unique",    0)
        total["new_s2"]    += batch["s2"].get("unique",       0)
        total["new_oa"]    += batch["openalex"].get("unique", 0)
        total["total_new"] += batch["total_new"]

        # Update run record with final stats
        if not args.dry_run:
            update_run({
                "run_id":           run_id,
                "source_arxiv_raw": batch["arxiv"].get("raw",    0),
                "source_s2_raw":    batch["s2"].get("raw",       0),
                "source_oa_raw":    batch["openalex"].get("raw", 0),
                "source_arxiv_new": batch["arxiv"].get("unique",    0),
                "source_s2_new":    batch["s2"].get("unique",       0),
                "source_oa_new":    batch["openalex"].get("unique", 0),
                "total_new":        batch["total_new"],
                "completed_at":     datetime.now(
                                        timezone.utc
                                    ).isoformat(),
            })

        # Per-batch summary
        print(
            f"\n  arXiv    raw {batch['arxiv'].get('raw',0):>5} "
            f"→ new {batch['arxiv'].get('unique',0):>4} "
            f"(dup DOI:{batch['arxiv'].get('dup_by_doi',0)} "
            f"arXiv:{batch['arxiv'].get('dup_by_arxiv',0)} "
            f"batch:{batch['arxiv'].get('dup_in_batch',0)})"
        )
        print(
            f"  S2       raw {batch['s2'].get('raw',0):>5} "
            f"→ new {batch['s2'].get('unique',0):>4} "
            f"(dup DOI:{batch['s2'].get('dup_by_doi',0)} "
            f"arXiv:{batch['s2'].get('dup_by_arxiv',0)} "
            f"batch:{batch['s2'].get('dup_in_batch',0)})"
        )
        print(
            f"  OpenAlex raw {batch['openalex'].get('raw',0):>5} "
            f"→ new {batch['openalex'].get('unique',0):>4} "
            f"(dup DOI:{batch['openalex'].get('dup_by_doi',0)} "
            f"arXiv:{batch['openalex'].get('dup_by_arxiv',0)} "
            f"batch:{batch['openalex'].get('dup_in_batch',0)})"
        )
        print(f"  배치 신규: {batch['total_new']}개")

        # Delay between batches — longer if OA hit a 429 this batch
        if i < len(date_ranges) - 1:
            oa_raw = batch["openalex"].get("raw", 0)
            if args.source in ("all", "oa") and oa_raw == 0:
                print("  [OA] 이전 배치 429 감지 → 90초 쿨다운 대기 중...")
                await asyncio.sleep(90)
            else:
                await asyncio.sleep(5)

    # ── Final summary ─────────────────────────────────────
    db_total = get_paper_count() if not args.dry_run else "N/A"

    print(f"""
╔══════════════════════════════════════════════════╗
║   PaperFeed v2 — 수집 완료                       ║
╠══════════════════════════════════════════════════╣
║  Topic      : {config.topic_overview:<34}║
║  Mode       : {mode:<34}║
║  Batches    : {len(date_ranges):<34}║
╠══════════════════════════════════════════════════╣
║  arXiv   수집 raw : {total['raw_arxiv']:<28}║
║  arXiv   신규     : {total['new_arxiv']:<28}║
║  S2      수집 raw : {total['raw_s2']:<28}║
║  S2      신규     : {total['new_s2']:<28}║
║  OpenAlex수집 raw : {total['raw_oa']:<28}║
║  OpenAlex신규     : {total['new_oa']:<28}║
╠══════════════════════════════════════════════════╣
║  총 신규 저장     : {total['total_new']:<28}║
║  DB 전체 논문     : {str(db_total):<28}║
║  Dry run        : {str(args.dry_run):<28}║
╚══════════════════════════════════════════════════╝
""")


if __name__ == "__main__":
    asyncio.run(main())
