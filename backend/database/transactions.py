"""Run a synchronous unit of work in its own committed session off the event loop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.orm import Session

from backend.database.connection import db_manager

T = TypeVar("T")


async def run_in_thread_transaction(operation: Callable[[Session], T]) -> T:
    def run() -> T:
        with db_manager.session_local() as db:
            with db.begin():
                return operation(db)

    return await asyncio.to_thread(run)
