"""Serve curator callbacks: context, validation, application and verification."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.services.autonomous.policy import AutonomousPolicy
from backend.services.curation.callback_apply import CurationCallbackApply
from backend.services.curation.callback_context import CurationCallbackContext
from backend.services.curation.callback_validation import CurationCallbackValidation
from backend.services.curation.callback_verification import CurationCallbackVerification
from backend.services.curation.scheduled_policy import CurationScheduledPolicy
from backend.services.evaluation_service import EvaluationService
from backend.services.external_page_markdown_service import web_markdown_pending
from backend.services.paper_association_service import PaperAssociationService
from backend.services.paper_curation_jobs import (
    CodexPaperJobService,
    codex_paper_job_service,
)
from backend.services.paper_service import PaperService


class CodexCurationCallbackService(
    CurationCallbackContext,
    CurationCallbackValidation,
    CurationScheduledPolicy,
    CurationCallbackApply,
    CurationCallbackVerification,
):
    """Own callback projections and the single-apply mutation transaction."""

    def __init__(
        self,
        db: Session,
        *,
        job_service: CodexPaperJobService = codex_paper_job_service,
        evaluation_service: EvaluationService | None = None,
        association_service: PaperAssociationService | None = None,
        autonomous_policy: AutonomousPolicy | None = None,
        markdown_pending=web_markdown_pending,
    ) -> None:
        self.db = db
        self.markdown_pending = markdown_pending
        self.job_service = job_service
        self.evaluation_service = evaluation_service or EvaluationService(db)
        self.autonomous_policy = autonomous_policy or AutonomousPolicy()
        paper_service = PaperService(db)
        self.paper_associations = association_service or PaperAssociationService(
            db, paper_service.get_paper_by_id
        )
