import argparse
import sys
from pathlib import Path
from typing import TypedDict, cast

import yaml

MODES = {
    "format_source": "format_",
    "assembly_object": "asm_",
    "manual_image": "cpu_",
    "linked_program": "link_",
    "assembled_program": "program_",
}


class Header(TypedDict):
    name: str
    mode: str
    sources: dict[str, str]


class Segment(TypedDict):
    address: int
    hex: str


class Memory(TypedDict):
    size: int
    zero_fill: bool
    segments: list[Segment]


class Memories(TypedDict):
    pmem: Memory
    dmem: Memory


def check_equal(actual: object, expected: object) -> None:
    """Сравнивает результат проверки и эталон"""
    if actual != expected:
        raise AssertionError(f"Результат отличается от эталона: {actual!r} != {expected!r}")


def load_golden(path: Path) -> dict[str, object]:
    raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not all(isinstance(key, str) for key in raw):
        raise ValueError(f"{path}: эталон golden должен быть словарём")
    case = cast(dict[str, object], raw)
    if case.get("name") != path.stem:
        raise ValueError(f"{path}: name эталона golden должен повторять имя файла")
    mode = case.get("mode")
    if not isinstance(mode, str) or mode not in MODES or not path.stem.startswith(MODES[mode]):
        raise ValueError(f"{path}: недопустимый mode эталона golden или префикс имени файла")
    sources = case.get("sources")
    if not isinstance(sources, dict) or not sources:
        raise ValueError(f"{path}: требуется непустой словарь sources")
    for filename, source in sources.items():
        if not isinstance(filename, str) or not isinstance(source, str):
            raise ValueError(f"{path}: имена и содержимое в sources должны быть строками")
        relative = Path(filename)
        if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".asm":
            raise ValueError(f"{path}: путь к исходному файлу asm должен быть относительным")
    return case


def memory_bytes(memory: Memory) -> bytes:
    if memory["zero_fill"] is not True or memory["size"] < 0:
        raise ValueError("размер памяти не может быть отрицательным, требуется явный zero_fill")
    data = bytearray(memory["size"])
    previous_end = 0
    for segment in memory["segments"]:
        address, payload = segment["address"], bytes.fromhex(segment["hex"])
        if not previous_end <= address <= address + len(payload) <= len(data):
            raise ValueError("сегменты памяти перекрываются, не упорядочены или выходят за границы")
        data[address : address + len(payload)] = payload
        previous_end = address + len(payload)
    return bytes(data)


def trace_excerpt(trace: str, ranges: list[list[int]], ticks: int) -> str:
    lines = trace.splitlines(keepends=True)
    if ticks < 0 or len(lines) != ticks * 5:
        raise ValueError("журнал должен содержать пять строк на такт")
    for index in range(ticks):
        if not lines[index * 5].startswith(f"tick={index + 1:06d} "):
            raise ValueError("номера тактов в журнале должны идти подряд")
    if ticks == 0 and not ranges:
        return ""
    if not ranges or ranges[0][0] != 1 or ranges[-1][1] != ticks:
        raise ValueError("диапазоны журнала должны сохранять первый и последний такты")
    result = []
    cursor = 1
    for first, last in ranges:
        if not cursor <= first <= last <= ticks:
            raise ValueError("диапазоны журнала должны идти по порядку и не пересекаться")
        if cursor < first:
            result.append(f"... ticks {cursor}..{first - 1} omitted ({first - cursor} ticks)\n")
        result.extend(lines[(first - 1) * 5 : last * 5])
        cursor = last + 1
    return "".join(result)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args()
    paths = args.paths or sorted(
        (Path(__file__).resolve().parents[1] / "tests/golden").glob("*.yaml")
    )
    try:
        if not paths:
            raise ValueError("не найдены файлы эталонов golden")
        for path in paths:
            load_golden(path)
        sys.stdout.write(f"golden headers: {len(paths)} valid (read-only)\n")
        return 0
    except (OSError, ValueError, yaml.YAMLError) as error:
        sys.stderr.write(f"ошибка: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
