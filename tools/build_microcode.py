import sys
from pathlib import Path
from typing import TypedDict, cast

import yaml

# Поддерживаем запуск скрипта напрямую и импорт как модуля
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from microcode import FIELDS, ROM_SIZE, TRAP_ADDR, WORD_BITS


class Row(TypedDict):
    addr: int
    name: str
    signals: dict[str, int | str]


class Entry(TypedDict):
    name: str
    entry: int
    ticks: int


class RomSource(TypedDict):
    rom: list[Row]


class LutSource(TypedDict):
    dispatch: dict[int, Entry]


class Specification(RomSource, LutSource):
    pass


def load_spec(rom_path: Path, lut_path: Path) -> Specification:
    rom = cast(RomSource, yaml.safe_load(rom_path.read_text(encoding="utf-8")))
    lut = cast(LutSource, yaml.safe_load(lut_path.read_text(encoding="utf-8")))
    if set(rom) != {"rom"}:
        raise ValueError("YAML для ROM должен содержать только rom")
    if set(lut) != {"dispatch"}:
        raise ValueError("YAML для LUT должен содержать только dispatch")
    return {"rom": rom["rom"], "dispatch": lut["dispatch"]}


def encode(signals: dict[str, int | str]) -> int:
    word = 0
    for name, value in signals.items():
        field = FIELDS[name]
        number = field.get("values", {})[value] if isinstance(value, str) else value
        if not 0 <= number < (1 << field["width"]):
            raise ValueError(f"поле вне диапазона: {name}={number}")
        if "values" in field and number not in field["values"].values():
            raise ValueError(f"резервное значение поля: {name}={number}")
        word |= number << field["lsb"]
    return word


def build(spec: Specification) -> dict[str, bytes]:
    rows = {row["addr"]: row for row in spec["rom"]}
    if len(rows) != len(spec["rom"]):
        raise ValueError("повторный микроадрес")
    size = ROM_SIZE
    if any(not 0 <= addr < size for addr in rows):
        raise ValueError("микроадрес вне диапазона")
    trap = encode(rows[TRAP_ADDR]["signals"])
    words = [trap] * size
    for addr, row in rows.items():
        words[addr] = encode(row["signals"])
    image = b"".join(word.to_bytes(WORD_BITS // 8, "little") for word in words)
    lut = bytearray([TRAP_ADDR] * 256)
    for opcode, entry in spec["dispatch"].items():
        if not 0 <= opcode < len(lut) or entry["entry"] not in rows:
            raise ValueError("недопустимая запись dispatch")
        lut[opcode] = entry["entry"]
    return {
        "microcode-rom.bin": image,
        "opcode-lut.bin": bytes(lut),
    }


def main() -> int:
    directory = Path(__file__).resolve().parents[1] / "docs"
    artifacts = build(load_spec(directory / "microcode.yaml", directory / "opcode-lut.yaml"))
    for name, content in artifacts.items():
        path = directory / name
        path.write_bytes(content)
    sys.stdout.write(f"Сохранено файлов микрокода: {len(artifacts)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
