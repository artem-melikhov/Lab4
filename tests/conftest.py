from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path

import pytest

from tools.golden import check_equal


@pytest.fixture(scope="session", autouse=True)
def golden_files_are_read_only_during_tests() -> Iterator[None]:
    directory = Path(__file__).parent / "golden"
    before = {path.name: sha256(path.read_bytes()).digest() for path in directory.glob("*.yaml")}
    yield
    after = {path.name: sha256(path.read_bytes()).digest() for path in directory.glob("*.yaml")}
    check_equal(after, before)
