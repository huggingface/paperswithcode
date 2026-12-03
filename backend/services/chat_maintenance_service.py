"""Periodic chat sandbox, accounting, and durable-turn maintenance for the API process."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, date, datetime

from backend.config import Settings
from backend.database.connection import db_manager
from backend.database.transactions import run_in_thread_transaction
from backend.services.chat_detached_turn_service import ExpiredDetachedTurnReconciler
from backend.services.chat_durable_lifecycle_observer import (
    durable_lifecycle_observer,
)
from backend.services.chat_latency_service import ChatLatencyService
from backend.services.chat_spend.title_budget import (
    deliver_title_budget_alerts,
    reconcile_stale_title_calls,
)
from backend.services.chat_turn_runner import shared_sandbox_manager
from backend.services.deployment_lifecycle import deployment_lifecycle
from backend.services.chat_spend.openrouter_budget import (
    OpenRouterBudgetUnavailable,
    openrouter_budget_status,
)
from backend.services.chat_spend.openrouter_user_budget import (
    OpenRouterUserBudgetService,
)
from backend.utils.time import utc_now

logger = logging.getLogger(__name__)


class ChatMaintenanceService:
    """Replenish the sandbox pool at startup, then run the maintenance loop."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.manager = shared_sandbox_manager(settings)
        self._latency_cleanup_date: date | None = None
        self._openrouter_maintenance_date: date | None = None
        self._tasks: list[asyncio.Task] = []

    def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self.replenish_pool_at_startup()),
            asyncio.create_task(self.maintain_sandboxes()),
        ]

    async def stop(self) -> None:
        for task in reversed(self._tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks = []

    async def replenish_pool_at_startup(self) -> None:
        if not deployment_lifecycle.owns_active_slot():
            return
        try:
            await self.manager.reconcile()
            await self.reconcile_stale_latency()
            await self.manager.maintain_pool()
        except Exception as error:
            logger.warning(
                "chat blank pool startup replenishment failed error=%s",
                type(error).__name__,
            )

    async def maintain_sandboxes(self) -> None:
        while True:
            await asyncio.sleep(self.settings.chat_sandbox_watchdog_seconds)
            if not deployment_lifecycle.owns_active_slot():
                continue
            for operation in self._operations(utc_now().date()):
                try:
                    await operation()
                except Exception as error:
                    logger.warning(
                        "chat sandbox maintenance failed operation=%s error=%s",
                        operation.__name__,
                        type(error).__name__,
                    )

    def _operations(self, today: date) -> list:
        manager = self.manager
        operations = [
            manager.enforce_spend_cap,
            manager.deliver_spend_alerts,
            self.deliver_title_budget_alerts,
            self.reconcile_title_budget,
            manager.reconcile_spend_provider,
            manager.reconcile,
            self.reconcile_stale_latency,
            manager.maintain_pool,
            manager.reap_idle,
            manager.enforce_warm_cap,
            manager.expire_inactive_snapshots,
        ]
        if self.settings.chat_external_pi_admission_enabled:
            operations.append(self.reconcile_expired_detached_turns)
        if self.settings.chat_openai_direct_enabled:
            operations.append(self.reconcile_openai_accounting)
        operations.append(self.cleanup_terminal_turn_journals)
        if self._latency_cleanup_date != today:
            operations.append(self._dated(self.cleanup_latency, today))
        if (
            self.settings.chat_openrouter_server_funded_enabled
            and self._openrouter_maintenance_date != today
        ):
            operations.append(self._dated(self.maintain_openrouter_accounting, today))
        return operations

    @staticmethod
    def _dated(operation, today: date):
        async def run() -> None:
            await operation(today)

        run.__name__ = operation.__name__
        return run

    async def deliver_title_budget_alerts(self) -> None:
        await deliver_title_budget_alerts(self.settings)

    async def reconcile_title_budget(self) -> None:
        await asyncio.to_thread(reconcile_stale_title_calls, self.settings)

    async def reconcile_stale_latency(self) -> None:
        await asyncio.to_thread(self._reconcile_stale_chat_turns)

    @staticmethod
    def _reconcile_stale_chat_turns() -> dict[str, int]:
        with db_manager.session_local() as db:
            reconciled = ChatLatencyService(db).reconcile_stale_turns()
            db.commit()
        if sum(reconciled.values()):
            logger.warning(
                "chat stale turns reconciled complete=%d error=%d interrupted=%d",
                reconciled["complete"],
                reconciled["error"],
                reconciled["interrupted"],
            )
        return reconciled

    def _detached_turn_reconciler(self) -> ExpiredDetachedTurnReconciler:
        return ExpiredDetachedTurnReconciler(
            transaction=run_in_thread_transaction,
            observe=durable_lifecycle_observer(self.settings),
        )

    async def reconcile_expired_detached_turns(self) -> None:
        reconciled = await self._detached_turn_reconciler().reconcile(
            now=datetime.now(UTC),
            limit=min(self.settings.chat_max_concurrency, 100),
        )
        if reconciled:
            logger.warning(
                "expired detached chat turns reconciled outcomes=%s",
                ",".join(
                    f"{code}:{count}" for code, count in sorted(reconciled.items())
                ),
            )

    async def cleanup_terminal_turn_journals(self) -> None:
        await self._detached_turn_reconciler().cleanup_terminal_journals(
            now=datetime.now(UTC),
            replay_grace_seconds=self.settings.chat_turn_event_replay_grace_seconds,
            limit=self.settings.chat_turn_event_cleanup_batch_size,
        )

    async def reconcile_openai_accounting(self) -> None:
        from backend.services.chat_spend.openai_usage_reconciler import (
            ChatOpenAIUsageReconciler,
        )

        def run():
            with db_manager.session_local() as db:
                ChatOpenAIUsageReconciler(db, self.settings).run_once(batch_size=100)

        await asyncio.to_thread(run)

    async def cleanup_latency(self, today: date) -> None:
        with db_manager.session_local() as db:
            ChatLatencyService(db).cleanup()
            db.commit()
        self._latency_cleanup_date = today

    async def maintain_openrouter_accounting(self, today: date) -> None:
        settings = self.settings
        with db_manager.session_local() as db:
            service = OpenRouterUserBudgetService(db, settings)
            health = service.accounting_health()
            reconciliation = await service.reconcile_unknown(batch_size=100)
            cleanup = service.cleanup_retention(batch_size=500)
            db.commit()
        if health["stale_reservations"] or health["old_unknown_costs"]:
            logger.error(
                "openrouter accounting incidents stale_reservations=%d "
                "old_unknown_costs=%d",
                health["stale_reservations"],
                health["old_unknown_costs"],
            )
        try:
            provider = await openrouter_budget_status(settings)
            provider_microusd = round(provider.usage_monthly_usd * 1_000_000)
            drift = abs(provider_microusd - health["ledger_microusd"])
            if drift >= settings.chat_openrouter_drift_alert_microusd:
                logger.error(
                    "openrouter funded usage drift "
                    "ledger_microusd=%d provider_microusd=%d "
                    "drift_microusd=%d",
                    health["ledger_microusd"],
                    provider_microusd,
                    drift,
                )
        except OpenRouterBudgetUnavailable as error:
            logger.error(
                "openrouter management status unavailable error=%s",
                type(error).__name__,
            )
        self._openrouter_maintenance_date = today
        logger.info(
            "openrouter accounting maintenance reconciled=%d "
            "examined=%d deleted_calls=%d deleted_months=%d "
            "deleted_audit=%d",
            reconciliation["reconciled"],
            reconciliation["examined"],
            cleanup["provider_calls"],
            cleanup["monthly_usage"],
            cleanup["credential_audit"],
        )
