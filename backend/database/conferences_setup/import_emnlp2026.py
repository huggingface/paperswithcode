#!/usr/bin/env python3
"""Import EMNLP 2026 main-conference papers from ai-conferences/EMNLP2026.

Only rows with an arXiv ID are imported. New papers get their arXiv metadata
from batched export API queries.
"""

from __future__ import annotations

import argparse
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime

import httpx
from datasets import load_dataset
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.database.conferences_setup.import_cvpr2026 import link_conference
from backend.database.connection import db_manager
from backend.models.database import (
    Author,
    Conference,
    Paper,
    PaperAuthor,
    PaperConference,
    PaperTask,
    Task,
)
from backend.utils.keyword_matching import (
    apply_task_supersession_rules,
    create_keyword_patterns,
    find_matching_items_simple,
)

HF_DATASET = "ai-conferences/EMNLP2026"
PROCEEDING = "EMNLP 2026"
CONFERENCE_SLUG = "emnlp-2026"
CONFERENCE_URL = "https://2026.emnlp.org/"
CONFERENCE_HF_URL = "https://huggingface.co/datasets/ai-conferences/EMNLP2026"
CONFERENCE_DESCRIPTION = (
    "EMNLP (Conference on Empirical Methods in Natural Language Processing) is a "
    "flagship venue for empirical research in natural language processing and "
    "computational linguistics. Browse accepted main-conference papers from "
    "EMNLP 2026 in Budapest with code, tasks, evaluations, and Hugging Face "
    "artifacts where available."
)
AWARDS = {
    "Best Paper Award": "outstanding",
    "Outstanding Paper Award": "outstanding",
    "Best Social Impact Paper": "outstanding",
    "Best Theme Paper": "outstanding",
    "Best Resource Paper": "outstanding",
    "SAC Highlight Award": "honorable_mention",
}
ARXIV_API_URL = "https://export.arxiv.org/api/query"
ARXIV_BATCH_SIZE = 100
ARXIV_DELAY_SECONDS = 3.5
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


def upsert_conference(db: Session) -> Conference:
    conference = db.query(Conference).filter(Conference.slug == CONFERENCE_SLUG).first()
    values = {
        "name": PROCEEDING,
        "short_name": "EMNLP",
        "year": 2026,
        "url": CONFERENCE_URL,
        "start_date": date(2026, 10, 24),
        "end_date": date(2026, 10, 29),
        "venue": "HUNGEXPO Budapest Congress & Exhibition Center",
        "location": "Budapest, Hungary",
        "description": CONFERENCE_DESCRIPTION,
        "image_credit": f"[EMNLP 2026]({CONFERENCE_URL})",
        "hf_url": CONFERENCE_HF_URL,
    }
    if conference is None:
        conference = Conference(slug=CONFERENCE_SLUG, **values)
        db.add(conference)
    else:
        for field, value in values.items():
            setattr(conference, field, value)
    db.commit()
    db.refresh(conference)
    return conference


def clean(value) -> str:
    return str(value or "").strip()


def parse_entry(entry: ET.Element) -> dict:
    abs_url = clean(entry.findtext(f"{ATOM}id"))
    versioned_id = abs_url.rsplit("/abs/", 1)[-1]
    arxiv_id, _, version = versioned_id.rpartition("v")
    published = clean(entry.findtext(f"{ATOM}published"))
    primary = entry.find(f"{ARXIV_NS}primary_category")
    return {
        "arxiv_id": arxiv_id,
        "version": f"v{version}",
        "title": " ".join(clean(entry.findtext(f"{ATOM}title")).split()),
        "abstract": " ".join(clean(entry.findtext(f"{ATOM}summary")).split()),
        "date_published": datetime.fromisoformat(
            published.replace("Z", "+00:00")
        ).date(),
        "primary_category": primary.get("term") if primary is not None else None,
        "all_categories": [
            category.get("term") for category in entry.findall(f"{ATOM}category")
        ],
    }


def fetch_arxiv_metadata(arxiv_ids: list[str]) -> dict[str, dict]:
    metadata: dict[str, dict] = {}
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        for start in range(0, len(arxiv_ids), ARXIV_BATCH_SIZE):
            batch = arxiv_ids[start : start + ARXIV_BATCH_SIZE]
            response = client.get(
                ARXIV_API_URL,
                params={"id_list": ",".join(batch), "max_results": len(batch)},
            )
            response.raise_for_status()
            for entry in ET.fromstring(response.text).findall(f"{ATOM}entry"):
                if entry.find(f"{ATOM}published") is None:
                    continue
                row = parse_entry(entry)
                metadata[row["arxiv_id"]] = row
            print(f"  arXiv metadata: {len(metadata)}/{len(arxiv_ids)}")
            time.sleep(ARXIV_DELAY_SECONDS)
    return metadata


def find_paper(db: Session, arxiv_id: str) -> Paper | None:
    return (
        db.query(Paper)
        .filter(Paper.arxiv_id == arxiv_id, Paper.is_latest_version)
        .order_by(Paper.id.desc())
        .first()
    )


def create_paper(db: Session, row: dict, metadata: dict | None) -> Paper:
    paper = Paper(
        arxiv_id=clean(row["arxiv_id"]),
        title=clean(row.get("title")),
        abstract=clean(row.get("abstract")) or None,
        version="v1",
        is_latest_version=True,
        source="arxiv",
    )
    if metadata is not None:
        paper.version = metadata["version"]
        paper.date_published = metadata["date_published"]
        paper.primary_category = metadata["primary_category"]
        paper.all_categories = metadata["all_categories"]
        paper.abstract = paper.abstract or metadata["abstract"] or None
    db.add(paper)
    db.flush()
    return paper


def link_authors(db: Session, paper: Paper, names: list | None) -> int:
    added = 0
    seen: set[str] = set()
    for order, raw_name in enumerate(names or [], start=1):
        name = clean(raw_name)
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        author = db.query(Author).filter(Author.name == name).first()
        if author is None:
            author = Author(name=name)
            db.add(author)
            db.flush()
        db.add(PaperAuthor(paper_id=paper.id, author_id=author.id, author_order=order))
        added += 1
    return added


def set_award(db: Session, paper: Paper, conference: Conference, award: str) -> None:
    link = (
        db.query(PaperConference)
        .filter(
            PaperConference.paper_id == paper.id,
            PaperConference.conference_id == conference.id,
        )
        .one()
    )
    link.award = award


def load_rows() -> list[dict]:
    rows = [dict(row) for row in load_dataset(HF_DATASET, split="train")]
    return [row for row in rows if clean(row.get("arxiv_id"))]


def import_rows(
    db: Session, conference: Conference, rows: list[dict], metadata: dict[str, dict]
) -> dict[str, int]:
    stats = {
        "papers_created": 0,
        "papers_existing": 0,
        "created_without_arxiv_metadata": 0,
        "conference_links_added": 0,
        "authors_added": 0,
        "awards_set": 0,
    }
    for index, row in enumerate(rows, start=1):
        arxiv_id = clean(row["arxiv_id"])
        paper = find_paper(db, arxiv_id)
        if paper is None:
            paper = create_paper(db, row, metadata.get(arxiv_id))
            stats["papers_created"] += 1
            stats["created_without_arxiv_metadata"] += arxiv_id not in metadata
            stats["authors_added"] += link_authors(db, paper, row.get("authors"))
        else:
            stats["papers_existing"] += 1

        if not paper.proceeding:
            paper.proceeding = PROCEEDING
        if not paper.conference_url_abs and clean(row.get("paper_url")):
            paper.conference_url_abs = clean(row["paper_url"])
        if link_conference(db, paper, conference):
            stats["conference_links_added"] += 1
        db.flush()

        award = AWARDS.get(clean(row.get("award")))
        if award:
            set_award(db, paper, conference, award)
            stats["awards_set"] += 1

        if index % 500 == 0:
            db.commit()
            print(f"  processed {index} papers...")

    db.commit()
    return stats


def link_tasks(db: Session, conference: Conference) -> int:
    tasks = db.query(Task).filter(Task.keywords.is_not(None), Task.keywords != "").all()
    task_rows = [
        {"id": task.id, "slug": task.slug, "keywords": task.keywords} for task in tasks
    ]
    case_sensitive, case_insensitive = create_keyword_patterns(task_rows)
    slug_to_id = {task.slug: task.id for task in tasks}
    task_keywords_by_slug = {
        task.slug: [
            keyword.strip() for keyword in task.keywords.split(",") if keyword.strip()
        ]
        for task in tasks
    }
    papers = (
        db.query(Paper)
        .join(PaperConference, PaperConference.paper_id == Paper.id)
        .filter(PaperConference.conference_id == conference.id)
        .all()
    )

    links: list[dict[str, int | str]] = []
    for paper in papers:
        text = " ".join(part for part in (paper.title, paper.abstract) if part)
        task_ids = find_matching_items_simple(text, case_sensitive, case_insensitive)
        task_ids = apply_task_supersession_rules(
            task_ids, slug_to_id, text, paper.title, task_keywords_by_slug
        )
        links.extend(
            {"paper_id": paper.id, "task_id": task_id, "source": "auto"}
            for task_id in task_ids
        )

    if links:
        statement = insert(PaperTask).values(links)
        db.execute(
            statement.on_conflict_do_nothing(
                index_elements=[PaperTask.paper_id, PaperTask.task_id]
            )
        )
        db.commit()
    return len(links)


def main() -> None:
    parser = argparse.ArgumentParser(description="Import EMNLP 2026 papers")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    print(f"Loading {HF_DATASET}...")
    rows = load_rows()
    print(f"  rows with arXiv IDs: {len(rows)}")

    with db_manager.session_local() as db:
        missing_ids = [
            clean(row["arxiv_id"])
            for row in rows
            if find_paper(db, clean(row["arxiv_id"])) is None
        ]
        print(f"  papers to create: {len(missing_ids)}")
        if args.dry_run:
            return

        metadata = fetch_arxiv_metadata(missing_ids)
        conference = upsert_conference(db)
        print(f"Conference id={conference.id} slug={conference.slug}")
        stats = import_rows(db, conference, rows, metadata)
        print("Tagging EMNLP 2026 papers by task keywords (add-only)...")
        stats["task_links_emitted"] = link_tasks(db, conference)

    print("Import complete:")
    for key, value in stats.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
