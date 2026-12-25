from __future__ import annotations

import tempfile

import pytest

from alt import schemas as s
from alt.real_service import RealService


@pytest.fixture
def service(tmp_path):
    """The real service without its worker. `support.drain` runs the queue instead."""
    service = RealService(tmp_path / "data", run_worker=False)
    yield service
    service.close()


@pytest.fixture
def project(service):
    return service.create_project(s.ProjectCreate(name="Gudang")).id


@pytest.fixture(scope="session", autouse=True)
def _temporary_files_stay_together(tmp_path_factory):
    """Mock services keep their files in the temp folder. Let pytest clean them up."""
    before, tempfile.tempdir = tempfile.tempdir, str(tmp_path_factory.mktemp("temp"))
    yield
    tempfile.tempdir = before
