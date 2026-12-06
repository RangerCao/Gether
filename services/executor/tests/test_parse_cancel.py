import asyncio

import pytest

from app.services.parse_service import ParseService


class FakeRepository:
    def __init__(self, changed: bool = True) -> None:
        self.changed = changed
        self.cancelled: list[str] = []

    async def cancel_task(self, task_id: str) -> bool:
        self.cancelled.append(task_id)
        return self.changed


@pytest.mark.asyncio
async def test_request_cancel_sets_event_and_updates_repository():
    repository = FakeRepository()
    service = ParseService(
        repository=repository,  # type: ignore[arg-type]
        pipeline=None,  # type: ignore[arg-type]
        sources=None,  # type: ignore[arg-type]
    )

    assert await service.request_cancel("task-1") is True
    assert repository.cancelled == ["task-1"]
    assert service._cancel_events["task-1"].is_set()


@pytest.mark.asyncio
async def test_request_cancel_keeps_event_when_already_finished():
    repository = FakeRepository(changed=False)
    service = ParseService(
        repository=repository,  # type: ignore[arg-type]
        pipeline=None,  # type: ignore[arg-type]
        sources=None,  # type: ignore[arg-type]
    )

    assert await service.request_cancel("task-2") is False
    assert isinstance(service._cancel_events["task-2"], asyncio.Event)
