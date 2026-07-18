"""Regression tests for the ONGEKI binding service."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

from services.ongeki_service import OngekiBindingRepository, OngekiService


class _TrackingRepository(OngekiBindingRepository):
    def __init__(self) -> None:
        super().__init__()
        self.indexes_ready = False

    async def setup_indexes(self) -> None:
        self.indexes_ready = True


async def test_service_exposes_repository_and_sets_it_up():
    repository = _TrackingRepository()
    service = OngekiService(
        api_base="http://127.0.0.1:8090/",
        repository=repository,
    )

    assert service.repository is repository
    assert service.api_base == "http://127.0.0.1:8090"

    await service.setup()
    assert repository.indexes_ready is True


async def test_memory_binding_round_trip():
    repository = OngekiBindingRepository()
    service = OngekiService(api_base="http://127.0.0.1:8090", repository=repository)

    await repository.set(123, 4)
    assert await service.get_uid(123) == 4
    assert await service.unbind(123) is True
    assert await service.get_uid(123) is None
