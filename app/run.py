"""
PaperFeed v2 — CLI entrypoint

Pipeline:
  For each 6-month date batch:
    1. fetch arXiv   → in-memory dedup → store unique
    2. fetch S2      → in-memory dedup → store unique
    3. fetch OA      → in-memory dedup → store unique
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
    get_all_doi_set,
    get_all_arxiv_id_set,
)
from app.fetcher import (
    fetch_arxiv,
    fetch_semantic_scholar,
    fetch_openalex,
)
from app.store import store_papers
from app.deduplicator import InMemoryStore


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
    Hybrid 3-phase pipeline per batch.

    Phase 1 — Fetch + in-memory cross-source dedup (InMemoryStore)
      arXiv fetch → normalize → add_or_merge (O(1) hash)
      S2 fetch    → normalize → add_or_merge (cross-source dups merged)
      OA streaming → 200/page → normalize → add_or_merge

    Phase 2 — DB key-set load once → filter in-memory vs DB
      get_all_doi_set + get_all_arxiv_id_set : 1 SELECT each (whole batch)
      get_unique_vs_db : O(n+m) single pass

    Phase 3 — Store unique papers
      Single transaction for all sources combined
    """
    mem = InMemoryStore()

    # ── Phase 1: Fetch + in-memory cross-source dedup ─────────────────────

    if source in ("all", "arxiv"):
        print(f"\n  [arXiv] Fetching...")
        for p in await fetch_arxiv(config, date_from, date_to):
            mem.add_or_merge(p)
        print(
            f"  [arXiv] raw {mem.raw_count('arxiv')} "
            f"→ cross-dup removed {mem.cross_dup_count('arxiv')}"
        )

    if source in ("all", "s2"):
        print(f"\n  [S2] Fetching...")
        for p in await fetch_semantic_scholar(config, date_from, date_to):
            mem.add_or_merge(p)
        print(
            f"  [S2] raw {mem.raw_count('semantic_scholar')} "
            f"→ cross-dup removed {mem.cross_dup_count('semantic_scholar')}"
        )

    if source in ("all", "oa"):
        print(f"\n  [OA] Fetching...")
        async for page_papers in fetch_openalex(config, date_from, date_to):
            for p in page_papers:
                mem.add_or_merge(p)
        print(
            f"\n  [OA] raw {mem.raw_count('openalex')} "
            f"→ cross-dup removed {mem.cross_dup_count('openalex')}"
        )

    print(f"\n  [in-memory] total {mem.total} (cross-source dedup complete)")

    # ── Phase 2: DB key-set load once → filter in-memory vs DB ───────────

    conn       = get_connection() if not dry_run else None
    total_new  = 0
    unique     = []

    try:
        if not dry_run:
            doi_set      = get_all_doi_set(conn)
            arxiv_id_set = get_all_arxiv_id_set(conn)
            unique       = mem.get_unique_vs_db(doi_set, arxiv_id_set)
            db_dups      = mem.total - len(unique)
            print(
                f"  [DB dedup] removed {db_dups} existing DB duplicates "
                f"→ {len(unique)} new"
            )
        else:
            unique = mem._papers  # dry-run: treat all as unique

        # ── Phase 3: Store ────────────────────────────────────────────────

        if not dry_run and unique:
            total_new = store_papers(
                papers        = unique,
                run_id        = run_id,
                keywords_used = ",".join(config.search_keywords),
                conn          = conn,
            )
        elif dry_run:
            total_new = len(unique)

    finally:
        if conn:
            conn.close()

    # Per-source new counts (by primary source of each stored paper)
    new_by_src: dict[str, int] = {
        "arxiv": 0, "semantic_scholar": 0, "openalex": 0
    }
    for p in unique:
        src = p.source if p.source in new_by_src else "openalex"
        new_by_src[src] += 1

    return {
        "run_id":    run_id,
        "date_from": date_from,
        "date_to":   date_to,
        "arxiv": {
            "raw":       mem.raw_count("arxiv"),
            "unique":    new_by_src["arxiv"],
            "cross_dup": mem.cross_dup_count("arxiv"),
        },
        "s2": {
            "raw":       mem.raw_count("semantic_scholar"),
            "unique":    new_by_src["semantic_scholar"],
            "cross_dup": mem.cross_dup_count("semantic_scholar"),
        },
        "openalex": {
            "raw":       mem.raw_count("openalex"),
            "unique":    new_by_src["openalex"],
            "cross_dup": mem.cross_dup_count("openalex"),
        },
        "total_new": total_new,
    }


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
        help="Source selection: all (default) / arxiv / s2 / oa",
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
            f"  Batch {i+1}/{len(date_ranges)} "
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
            f"(cross-dup: {batch['arxiv'].get('cross_dup',0)})"
        )
        print(
            f"  S2       raw {batch['s2'].get('raw',0):>5} "
            f"→ new {batch['s2'].get('unique',0):>4} "
            f"(cross-dup: {batch['s2'].get('cross_dup',0)})"
        )
        print(
            f"  OpenAlex raw {batch['openalex'].get('raw',0):>5} "
            f"→ new {batch['openalex'].get('unique',0):>4} "
            f"(cross-dup: {batch['openalex'].get('cross_dup',0)})"
        )
        print(f"  Batch new: {batch['total_new']}")

        # Delay between batches — longer if OA hit a 429 this batch
        if i < len(date_ranges) - 1:
            oa_raw = batch["openalex"].get("raw", 0)
            if args.source in ("all", "oa") and oa_raw == 0:
                print("  [OA] Previous batch 429 detected → waiting 90s cooldown...")
                await asyncio.sleep(90)
            else:
                await asyncio.sleep(5)

    # ── Final summary ─────────────────────────────────────
    db_total = get_paper_count() if not args.dry_run else "N/A"

    print(f"""
╔══════════════════════════════════════════════════╗
║   PaperFeed v2 — Collection Complete             ║
╠══════════════════════════════════════════════════╣
║  Topic      : {config.topic_overview:<34}║
║  Mode       : {mode:<34}║
║  Batches    : {len(date_ranges):<34}║
╠══════════════════════════════════════════════════╣
║  arXiv    raw fetched : {total['raw_arxiv']:<23}║
║  arXiv    new stored  : {total['new_arxiv']:<23}║
║  S2       raw fetched : {total['raw_s2']:<23}║
║  S2       new stored  : {total['new_s2']:<23}║
║  OpenAlex raw fetched : {total['raw_oa']:<23}║
║  OpenAlex new stored  : {total['new_oa']:<23}║
╠══════════════════════════════════════════════════╣
║  Total new stored     : {total['total_new']:<23}║
║  Total papers in DB   : {str(db_total):<23}║
║  Dry run              : {str(args.dry_run):<23}║
╚══════════════════════════════════════════════════╝
""")


if __name__ == "__main__":
    asyncio.run(main())
