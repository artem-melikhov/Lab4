from pathlib import Path
from typing import cast

import pytest

from tools.format_asm import format_source
from tools.golden import Header, check_equal, load_golden
from translator import ObjectFile, assemble


class Golden(Header):
    filename: str
    expected: dict[str, object]


CASES = sorted((Path(__file__).parent / "golden").glob("asm_*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_assembler_golden(path: Path, tmp_path: Path) -> None:
    case = cast(Golden, load_golden(path))
    check_equal(case["mode"], "assembly_object")
    check_equal(set(case["sources"]), {case["filename"]})
    source = case["sources"][case["filename"]]
    check_equal(format_source(source), source)
    obj = assemble(source, case["filename"])
    check_equal(obj.to_dict(), case["expected"])
    output = tmp_path / "unit.obj"
    output.write_text(obj.to_json())
    restored = ObjectFile.from_json(output.read_text())
    check_equal(restored.to_dict(), case["expected"])
