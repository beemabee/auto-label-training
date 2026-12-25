from __future__ import annotations

import tempfile

import pytest


@pytest.fixture(scope="session", autouse=True)
def _temporary_files_stay_together(tmp_path_factory):
    """Mock services keep their files in the temp folder. Let pytest clean them up."""
    before, tempfile.tempdir = tempfile.tempdir, str(tmp_path_factory.mktemp("temp"))
    yield
    tempfile.tempdir = before
