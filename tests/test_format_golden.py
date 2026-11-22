from pathlib import Path
from typing import cast

import pytest

from tools.format_asm import format_source
from tools.golden import check_equal
from tools.golden import load_golden as read_case

GOLDENS = sorted((Path(__file__).parent / "golden").glob("format_*.yaml"))


def load_golden(path: Path) -> tuple[str, str]:
    data = read_case(path)
    sources = cast(dict[str, str], data["sources"])
    if data["mode"] != "format_source" or len(sources) != 1:
        raise ValueError(f"недопустимый golden-тест форматтера: {path}")
    formatted = data["formatted"]
    if not isinstance(formatted, str):
        raise TypeError(f"значение formatted должно быть строкой: {path}")
    return next(iter(sources.values())), formatted


@pytest.mark.parametrize("path", GOLDENS, ids=[path.stem for path in GOLDENS])
def test_golden(path: Path) -> None:
    source, expected = load_golden(path)
    check_equal(format_source(source), expected)
    check_equal(format_source(expected), expected)
