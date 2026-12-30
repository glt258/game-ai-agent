"""Local story editing with no model, Canon or runtime write path."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from persistence.errors import (
    PersistenceCommitAppliedError,
    PersistenceError,
    PersistenceIntegrityError,
    PersistenceRecordNotFoundError,
)
from persistence.sqlite_safety import SQLiteSafetyError
from persistence.sqlite_store import PersistenceUnitOfWork
from persistence.story_drafts import StoryDraftRepository, StoryDraftRevisionConflict

from ..errors import WebApplicationError
from ..schemas.story_drafts import (
    StoryDraftContent,
    StoryDraftHistory,
    StoryDraftList,
    StoryDraftRecord,
)

LOGGER = logging.getLogger(__name__)


def _record(row: dict[str, object]) -> StoryDraftRecord:
    """Validate stored data before returning it, including the list-view projection."""
    payload = row.pop("payload_json")
    if not isinstance(payload, str):
        raise PersistenceIntegrityError("Story draft payload must be JSON text")
    draft = StoryDraftContent.model_validate_json(payload)
    if draft.title != row["title"]:
        raise PersistenceIntegrityError("Story draft title does not match its snapshot")
    return StoryDraftRecord.model_validate({**row, "draft": draft})


class StoryDraftApplication:
    """Bind all reads and explicit saves to the active Studio database."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

    @contextmanager
    def _repository(self, *, write: bool = False) -> Iterator[StoryDraftRepository]:
        try:
            # Reserve the writer before checking the editor's base revision across processes.
            with PersistenceUnitOfWork(
                self.database_path, transaction_mode="IMMEDIATE" if write else "DEFERRED"
            ) as unit:
                yield StoryDraftRepository(unit.connection)
        except PersistenceCommitAppliedError:
            # The global handler reports a committed change with a stale watermark.
            raise
        except PersistenceRecordNotFoundError as error:
            raise WebApplicationError(
                "STORY_DRAFT_NOT_FOUND",
                "找不到这份剧情草稿或指定版本。",
                status_code=404,
                stage="story_drafts",
                retryable=False,
            ) from error
        except StoryDraftRevisionConflict as error:
            raise WebApplicationError(
                "STORY_DRAFT_REVISION_CONFLICT",
                "草稿已有其他更新，请保留当前编辑并对照最新版本。",
                status_code=409,
                stage="story_drafts",
                retryable=False,
                details={"current_revision": error.current_revision},
            ) from error
        except (sqlite3.Error, PersistenceError, SQLiteSafetyError, ValidationError) as error:
            # SQLite and validation diagnostics may contain paths or private script text.
            LOGGER.error("story_draft_storage_error cause_type=%s", type(error).__name__)
            raise WebApplicationError(
                "STORY_DRAFT_STORAGE_ERROR",
                "剧情草稿读写失败，请检查本地存储和数据完整性。",
                status_code=500,
                stage="story_drafts",
                retryable=False,
            ) from error

    def list_drafts(self) -> StoryDraftList:
        with self._repository() as repo:
            return StoryDraftList.model_validate({"drafts": repo.list_drafts()})

    def versions(self, draft_id: str) -> StoryDraftHistory:
        with self._repository() as repo:
            return StoryDraftHistory.model_validate({"versions": repo.versions(draft_id)})

    def get(self, draft_id: str, revision: int | None = None) -> StoryDraftRecord:
        with self._repository() as repo:
            return _record(repo.get(draft_id, revision))

    def create(self, draft: StoryDraftContent) -> StoryDraftRecord:
        with self._repository(write=True) as repo:
            return _record(repo.create(draft.title, draft.model_dump_json()))

    def save(
        self, draft_id: str, expected_revision: int, draft: StoryDraftContent
    ) -> StoryDraftRecord:
        with self._repository(write=True) as repo:
            return _record(
                repo.save(draft_id, expected_revision, draft.title, draft.model_dump_json())
            )
