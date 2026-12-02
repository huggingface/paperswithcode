"""The paper curation job service: queue, dispatcher, budget, lifecycle and views."""

from __future__ import annotations

import threading

from huggingface_hub import HfApi

from backend.config import Settings
from backend.services.curation.dispatcher import CurationDispatcher
from backend.services.curation.job_lifecycle import CurationJobLifecycle
from backend.services.curation.job_queue import CurationJobQueue
from backend.services.curation.job_views import CurationJobViews
from backend.services.curation.usage_budget import CurationUsageBudget


class CodexPaperJobService(
    CurationJobViews,
    CurationJobQueue,
    CurationUsageBudget,
    CurationDispatcher,
    CurationJobLifecycle,
):
    """Persist, launch, reconcile, and authenticate one shared remote worker."""

    def __init__(self, hf_api: HfApi | None = None) -> None:
        self._hf_api = hf_api
        self._read_reconcile_lock = threading.Lock()
        self._last_read_reconcile = float("-inf")

    def _api(self, settings: Settings) -> HfApi:
        return self._hf_api or HfApi(token=settings.codex_jobs_token)


codex_paper_job_service = CodexPaperJobService()
