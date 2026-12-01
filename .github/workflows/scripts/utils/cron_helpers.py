#!/usr/bin/env python3
"""
Shared utilities and base classes for CRON jobs.

This module provides common functionality for all cron jobs including:
- Base class with logging setup
- Error handling and notifications
- Execution time tracking
- Database connection helpers
"""

import logging
import traceback
from abc import ABC, abstractmethod
from datetime import datetime, timezone, timedelta
from typing import Optional
import psycopg2
from psycopg2.extras import RealDictCursor
from pathlib import Path
import os

from backend.config import get_settings
from backend.services.cron.log_parser import (  # noqa: F401
    MAX_CRON_LOG_READ_BYTES,
    get_cron_job_status,
)


class CronJobBase(ABC):
    """
    Base class for all CRON jobs with common functionality.

    Provides:
    - Structured logging with rotation
    - Execution time tracking
    - Error handling and notifications
    - Database connection management
    """

    def __init__(self, job_name: str, log_level: str = "INFO"):
        """
        Initialize the cron job.

        Args:
            job_name: Unique name for this cron job
            log_level: Logging level (DEBUG, INFO, WARNING, ERROR)
        """
        self.job_name = job_name
        self.log_level = log_level
        self.start_time: Optional[datetime] = None
        self.end_time: Optional[datetime] = None

        # Set up logging
        self.logger = self._setup_logging()

    def _setup_logging(self) -> logging.Logger:
        """Set up logging for the cron job."""
        # Create logs directory if it doesn't exist
        logs_dir = Path(
            os.environ.get("PWC_CRON_LOG_DIR", Path(__file__).parent.parent / "logs")
        )
        logs_dir.mkdir(parents=True, exist_ok=True)

        # Create log file with date
        today = datetime.now().strftime("%Y%m%d")
        log_file = logs_dir / f"{self.job_name}_{today}.log"

        # Set up logger
        logger = logging.getLogger(f"cron.{self.job_name}")
        logger.setLevel(getattr(logging, self.log_level.upper()))

        # Remove existing handlers to avoid duplicates
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)

        # File handler
        file_handler = logging.FileHandler(log_file)
        file_formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )
        file_handler.setFormatter(file_formatter)
        logger.addHandler(file_handler)

        # Console handler for immediate feedback
        console_handler = logging.StreamHandler()
        console_formatter = logging.Formatter(
            "%(asctime)s - %(levelname)s - %(message)s"
        )
        console_handler.setFormatter(console_formatter)
        logger.addHandler(console_handler)

        return logger

    def get_database_connection(self):
        """Get a database connection using psycopg2 with timeouts."""
        try:
            settings = get_settings()
            return psycopg2.connect(
                host=settings.db_host,
                port=settings.db_port,
                database=settings.db_name,
                user=settings.db_user,
                password=settings.db_password,
                connect_timeout=10,  # 10 second connection timeout
                options="-c statement_timeout=30000",  # 30 second query timeout
            )
        except Exception as e:
            self.logger.error(f"Failed to connect to database: {e}")
            raise

    def execute(self) -> bool:
        """
        Execute the cron job with proper error handling and logging.

        Returns:
            True if job completed successfully, False otherwise
        """
        self.start_time = datetime.now(timezone.utc)

        self.logger.info(f"Starting cron job: {self.job_name}")
        self.logger.info(
            "Release ID: %s", os.environ.get("PWC_RELEASE_ID", "development")
        )
        self.logger.info(f"Start time: {self.start_time.isoformat()}")

        try:
            # Run the main job logic
            self.run()

            self.end_time = datetime.now(timezone.utc)
            duration = (self.end_time - self.start_time).total_seconds()

            self.logger.info(f"Cron job completed successfully: {self.job_name}")
            self.logger.info(f"End time: {self.end_time.isoformat()}")
            self.logger.info(f"Duration: {duration:.2f} seconds")

            return True

        except Exception as e:
            self.end_time = datetime.now(timezone.utc)
            duration = (self.end_time - self.start_time).total_seconds()

            self.logger.error(f"Cron job failed: {self.job_name}")
            self.logger.error(f"Error: {str(e)}")
            self.logger.error(f"Traceback:\n{traceback.format_exc()}")
            self.logger.error(f"Duration before failure: {duration:.2f} seconds")

            # Optionally send notifications for critical failures
            self._handle_failure(e)

            return False

    def _handle_failure(self, error: Exception):
        """
        Handle job failure - can be overridden for custom notification logic.

        Args:
            error: The exception that caused the failure
        """
        # Base implementation - just log the error
        # Subclasses can override to send emails, Slack notifications, etc.
        pass

    @abstractmethod
    def run(self):
        """
        Main execution logic for the cron job.
        Must be implemented by subclasses.
        """
        pass


class DatabaseCronJob(CronJobBase):
    """
    Specialized base class for cron jobs that work with the database.

    Provides additional database-specific utilities and connection management.
    """

    def __init__(self, job_name: str, log_level: str = "INFO"):
        super().__init__(job_name, log_level)
        self.connection = None

    def execute(self) -> bool:
        """Execute with database connection management."""
        try:
            self.connection = self.get_database_connection()
            return super().execute()
        finally:
            if self.connection:
                self.connection.close()
                self.logger.debug("Database connection closed")

    def execute_query(self, query: str, params: tuple = None) -> list:
        """
        Execute a database query and return results.

        Args:
            query: SQL query to execute
            params: Query parameters

        Returns:
            List of query results as dictionaries
        """
        if not self.connection:
            raise RuntimeError("No database connection available")

        try:
            with self.connection.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(query, params)
                if cursor.description:  # SELECT query
                    return cursor.fetchall()
                else:  # INSERT/UPDATE/DELETE query
                    self.connection.commit()
                    return []
        except Exception as e:
            self.connection.rollback()
            self.logger.error(f"Database query failed: {e}")
            self.logger.error(f"Query: {query}")
            if params:
                self.logger.error(f"Parameters: {params}")
            raise

    def get_table_count(self, table_name: str) -> int:
        """Get the number of rows in a table."""
        result = self.execute_query(f"SELECT COUNT(*) as count FROM {table_name}")
        return result[0]["count"] if result else 0

    def vacuum_analyze_table(self, table_name: str):
        """Perform VACUUM ANALYZE on a table."""
        self.logger.info(f"Running VACUUM ANALYZE on {table_name}")
        # VACUUM cannot be run in a transaction, so we need a separate connection
        try:
            settings = get_settings()
            conn = psycopg2.connect(
                host=settings.db_host,
                port=settings.db_port,
                database=settings.db_name,
                user=settings.db_user,
                password=settings.db_password,
            )
            conn.autocommit = True
            with conn.cursor() as cursor:
                cursor.execute(f"VACUUM ANALYZE {table_name}")
            conn.close()
            self.logger.info(f"VACUUM ANALYZE completed for {table_name}")
        except Exception as e:
            self.logger.error(f"VACUUM ANALYZE failed for {table_name}: {e}")
            # Don't raise the exception - this is optional maintenance


def cleanup_old_logs(days_to_keep: int = 30):
    """
    Clean up old log files from the cron logs directory.

    Args:
        days_to_keep: Number of days of logs to keep
    """
    logs_dir = Path(__file__).parent.parent / "logs"
    if not logs_dir.exists():
        return

    cutoff_date = datetime.now() - timedelta(days=days_to_keep)

    for log_file in logs_dir.glob("*.log"):
        try:
            # Extract date from filename (assuming format: jobname_YYYYMMDD.log)
            parts = log_file.stem.split("_")
            if len(parts) >= 2:
                date_str = parts[-1]
                if len(date_str) == 8 and date_str.isdigit():
                    file_date = datetime.strptime(date_str, "%Y%m%d")
                    if file_date < cutoff_date:
                        log_file.unlink()
                        print(f"Deleted old log file: {log_file}")
        except (ValueError, OSError) as e:
            print(f"Error processing log file {log_file}: {e}")
