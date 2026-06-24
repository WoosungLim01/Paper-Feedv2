"""
PaperFeed v2 — Configuration loader
Reads survey_config.json + .env environment variables
"""

import json
import os
from dataclasses import dataclass, field
from typing import List
from dotenv import load_dotenv

load_dotenv()

DATA_DIR        = os.environ.get("DATA_DIR", "data")
DB_PATH         = os.environ.get("DB_PATH", "data/paperfeed.db")
REQUEST_TIMEOUT = int(os.environ.get("REQUEST_TIMEOUT", "15"))


@dataclass
class SurveyConfig:
    topic_overview:       str
    research_questions:   List[str]
    question_context:     str
    query_hints:          List[str]
    search_keywords:      List[str]
    collection_mode:      str        # "bulk" | "incremental"
    bulk_date_from:       str        # "YYYY-MM-DD"
    bulk_date_to:         str        # "YYYY-MM-DD"
    bulk_interval_months: int
    timeline_from_year:   int
    timeline_to_year:     int


def load_config(data_dir: str = DATA_DIR) -> SurveyConfig:
    path = os.path.join(data_dir, "survey_config.json")
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return SurveyConfig(
        topic_overview       = raw["topic_overview"],
        research_questions   = raw.get("research_questions", []),
        question_context     = raw.get("question_context", ""),
        query_hints          = raw.get("query_hints", []),
        search_keywords      = raw.get(
                                   "search_keywords",
                                   raw.get("query_hints", [])
                               ),
        collection_mode      = raw.get("collection_mode", "bulk"),
        bulk_date_from       = raw.get("bulk_date_from", "2023-01-01"),
        bulk_date_to         = raw.get("bulk_date_to",   "2025-12-31"),
        bulk_interval_months = raw.get("bulk_interval_months", 6),
        timeline_from_year   = raw.get("timeline_from_year", 2023),
        timeline_to_year     = raw.get("timeline_to_year",   2025),
    )
