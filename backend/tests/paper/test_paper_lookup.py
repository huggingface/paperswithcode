import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from backend.database import paper_merge
from backend.models.database import Base, Paper
from backend.services.papers.lookup import resolve_paper_row
from backend.utils.exceptions import PaperNotFoundError


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_element, _compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'lookup.db'}")
    Base.metadata.create_all(bind=engine, tables=[Paper.__table__])
    session = sessionmaker(bind=engine)()
    session.add_all(
        [
            Paper(
                id=1,
                title="Old",
                arxiv_id="2601.00001",
                version="v1",
                is_latest_version=False,
            ),
            Paper(id=2, title="New", arxiv_id="2601.00001", version="v2"),
            Paper(
                id=3,
                title="Report",
                source="external",
                source_url="https://example.com/report",
            ),
        ]
    )
    session.commit()
    redirects = {99: "3"}
    monkeypatch.setattr(
        paper_merge,
        "lookup_paper_merge_redirect",
        lambda _db, paper_id: redirects.get(paper_id),
    )
    yield session
    session.close()


def test_arxiv_identifier_resolves_to_the_latest_version(db):
    assert resolve_paper_row(db, "2601.00001").id == 2


def test_numeric_identifier_and_merge_redirect(db):
    assert resolve_paper_row(db, "3").id == 3
    assert resolve_paper_row(db, "99").id == 3


def test_missing_identifiers_keep_their_messages(db):
    with pytest.raises(PaperNotFoundError, match="^Paper with ID 42 not found$"):
        resolve_paper_row(db, "42")
    with pytest.raises(
        PaperNotFoundError, match="^No paper found for identifier '2601.09999'$"
    ):
        resolve_paper_row(db, "2601.09999")
