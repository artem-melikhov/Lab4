import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from image import ProgramImage, dump_image
from isa import BRANCH_OPS, MASK32, Opcode, decode
from translator import SECTIONS, ObjectFile, Relocation, Symbol


@dataclass(frozen=True)
class LinkResult:
    image: ProgramImage
    map_text: str
    source_map: dict[int, str]

    def debug_json(self) -> str:
        return (
            json.dumps(
                {f"0x{address:08x}": origin for address, origin in self.source_map.items()},
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) & -alignment


def address_space(section: str) -> str:
    return "pmem" if section == ".text" else "dmem"


def patch_word(word: int, relocation: Relocation, target: int, place: int, pmem_size: int) -> int:
    if not 0 <= target <= MASK32:
        raise ValueError("адрес релокации выходит за диапазон uint32")

    kind = relocation.kind

    if kind == "ABS32":
        if relocation.section != ".data":
            raise ValueError("релокация ABS32 должна находиться в секции data")

        return target

    if relocation.section != ".text":
        raise ValueError("релокация инструкции должна находиться в секции text")

    opcode = decode(word).opcode

    if kind == "HI16":
        if opcode != Opcode.LUI:
            raise ValueError("opcode не соответствует релокации HI16/LO16")

        value = target >> 16
    elif kind == "LO16":
        if opcode != Opcode.ORI:
            raise ValueError("opcode не соответствует релокации HI16/LO16")

        value = target & 0xFFFF
    else:
        if kind != "PCREL16" or opcode not in (BRANCH_OPS | {Opcode.JAL}):
            raise ValueError("opcode не соответствует релокации PCREL")
        if target % 4 or not 0 <= target <= pmem_size - 4:
            raise ValueError("адрес перехода выходит за границы PMEM или не кратен 4")

        value = target - (place + 4)
        if not -32768 <= value <= 32767:
            raise ValueError(f"переполнение смещения {kind}")

    return (word & ~0xFFFF) | (value & 0xFFFF)


def link(
    objects: Sequence[ObjectFile],
    text_base: int = 0,
    data_base: int = 0,
    pmem_size: int = 65536,
    dmem_size: int = 65536,
) -> LinkResult:
    if not objects:
        raise ValueError("не заданы входные объектные файлы")
    if any(
        size % 4 or not minimum <= size <= 0xFFFFFFFC
        for size, minimum in ((pmem_size, 4), (dmem_size, 4096))
    ):
        raise ValueError("недопустимая конфигурация памяти")
    if text_base % 4 or not 0 <= text_base <= pmem_size:
        raise ValueError("недопустимый начальный адрес text")

    stack_base = dmem_size - 4096
    if not 0 <= data_base <= stack_base:
        raise ValueError("недопустимый начальный адрес data: вне области данных")

    for obj in objects:
        obj.validate()

    bases: dict[tuple[int, str], int] = {}
    starts = {".text": text_base, ".data": data_base}
    ends: dict[str, int] = {}
    sections_map = []

    for name in SECTIONS:
        if name == ".bss":
            starts[name] = align(ends[".data"], 4)

        cursor = starts[name]
        limit = pmem_size if name == ".text" else stack_base

        for index, obj in enumerate(objects):
            section = obj.sections[name]
            address = align(cursor, section.alignment)
            cursor = address + section.size
            if cursor > limit:
                raise ValueError(
                    f"{obj.source}: секция {name} выходит за границы памяти "
                    "или занимает область стека"
                )

            bases[index, name] = address
            sections_map.append(
                f"[{index}] {obj.source} {name} {address_space(name).upper()} "
                f"{address:08X} + {section.size} align {section.alignment}"
            )

        ends[name] = cursor

    exports: dict[str, tuple[int, Symbol]] = {}

    for index, obj in enumerate(objects):
        for name, symbol in obj.symbols.items():
            if symbol.binding == "global":
                if name in exports:
                    raise ValueError(f"повторный экспорт символа: {name}")
                exports[name] = (index, symbol)

    if "_start" not in exports:
        raise ValueError("отсутствует экспортируемый символ _start")

    resolved: dict[tuple[int, str], tuple[str, int]] = {}
    symbols_map = []

    for index, obj in enumerate(objects):
        for name, symbol in obj.symbols.items():
            owner, definition = index, symbol
            if symbol.binding == "extern":
                if name not in exports:
                    raise ValueError(f"{obj.source}: не найдено определение extern: {name}")
                owner, definition = exports[name]

            section_name = definition.section
            if section_name is None:
                raise ValueError("секция определённого символа не указана")

            address = bases[owner, section_name] + definition.offset
            resolved[index, name] = (section_name, address)
            symbols_map.append(
                f"[{index}] {obj.source} {name} {symbol.binding} {section_name} "
                f"{address_space(section_name).upper()} {address:08X}"
            )

    entry_owner, _ = exports["_start"]
    entry_section, entry = resolved[entry_owner, "_start"]
    if entry_section != ".text":
        raise ValueError("_start должен находиться в секции text")

    buffers = {name: bytearray(ends[name] - starts[name]) for name in (".text", ".data")}

    for index, obj in enumerate(objects):
        for name, buffer in buffers.items():
            offset = bases[index, name] - starts[name]
            payload = obj.sections[name].data
            buffer[offset : offset + len(payload)] = payload

    patches_map = []

    for index, obj in enumerate(objects):
        patched: set[tuple[str, int]] = set()

        for relocation in obj.relocations:
            try:
                key = (relocation.section, relocation.offset)
                if key in patched:
                    raise ValueError("релокации перекрываются")

                patched.add(key)

                if relocation.symbol is None:
                    symbol_section, symbol_address = ".text", 0
                else:
                    symbol_section, symbol_address = resolved[index, relocation.symbol]

                space = address_space(symbol_section)
                if relocation.space is not None and space != relocation.space:
                    raise ValueError("пространство адресов не соответствует релокации")
                if relocation.kind.startswith("PCREL") and symbol_section != ".text":
                    raise ValueError("адрес перехода должен находиться в секции text")

                target = symbol_address + relocation.addend
                place = bases[index, relocation.section] + relocation.offset
                offset = place - starts[relocation.section]
                buffer = buffers[relocation.section]
                word = int.from_bytes(buffer[offset : offset + 4], "little")

                value = patch_word(word, relocation, target, place, pmem_size)
                buffer[offset : offset + 4] = value.to_bytes(4, "little")

                patches_map.append(
                    f"[{index}] {obj.source} {relocation.section}+{relocation.offset:08X} "
                    f"{relocation.kind} {relocation.symbol or '<absolute>'} "
                    f"A={relocation.addend:+d} S={symbol_address:08X} P={place:08X} "
                    f"target={target:08X} word={value:08X} {space}"
                )
            except ValueError as error:
                raise ValueError(
                    f"{obj.source}: {relocation.section}+{relocation.offset:#x}: {error}"
                ) from error

    source_map = {}

    for index, obj in enumerate(objects):
        for position in obj.source_map:
            offset = position["offset"]
            if (
                position["section"] != ".text"
                or offset % 4
                or not 0 <= offset <= obj.sections[".text"].size - 4
            ):
                raise ValueError(f"{obj.source}: недопустимая позиция в карте исходных строк")

            address = bases[index, ".text"] + offset
            if address in source_map:
                raise ValueError(f"{obj.source}: повторная позиция в карте исходных строк")

            origin = f"{position['file']}:{position['line']}"
            if position["expansion"]:
                origin += " via " + " -> ".join(position["expansion"])

            source_map[address] = origin

    image = ProgramImage(
        entry=entry,
        text=bytes(buffers[".text"]),
        data=bytes(buffers[".data"]),
        text_base=text_base,
        data_base=data_base,
        bss_base=starts[".bss"],
        bss_size=ends[".bss"] - starts[".bss"],
    )

    map_text = (
        f"AC4 link map\nentry={entry:08X} pmem_size={pmem_size} "
        f"dmem_size={dmem_size} stack={stack_base:08X}..{dmem_size:08X}\n\nSECTIONS\n"
        + "\n".join(sections_map)
        + "\n\nSYMBOLS\n"
        + "\n".join(symbols_map)
        + "\n\nRELOCATIONS\n"
        + "\n".join(patches_map)
        + "\n"
    )

    return LinkResult(image, map_text, dict(sorted(source_map.items())))


def number(text: str) -> int:
    return int(text, 0)


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument("objects", nargs="+", type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    parser.add_argument("--text-base", type=number, default=0)
    parser.add_argument("--data-base", type=number, default=0)
    parser.add_argument("--pmem-size", type=number, default=65536)
    parser.add_argument("--dmem-size", type=number, default=65536)
    parser.add_argument("--map", type=Path, dest="link_map")
    parser.add_argument("--dump", type=Path)
    parser.add_argument("--debug", type=Path)

    args = parser.parse_args()

    try:
        output: Path = args.output
        map_path = args.link_map or output.with_suffix(".map")
        dump_path = args.dump or output.with_suffix(".dump")
        debug_path = args.debug or output.with_suffix(".debug.json")

        paths = [output, map_path, dump_path, debug_path]
        targets = {path.resolve() for path in paths}
        if len(targets) != len(paths) or targets.intersection(
            path.resolve() for path in args.objects
        ):
            raise ValueError(
                "пути выходных файлов должны различаться "
                "и не перезаписывать входные объектные файлы"
            )

        objects = [ObjectFile.from_json(path.read_text(encoding="utf-8")) for path in args.objects]

        result = link(
            objects,
            text_base=args.text_base,
            data_base=args.data_base,
            pmem_size=args.pmem_size,
            dmem_size=args.dmem_size,
        )

        binary = result.image.to_bytes()
        dump = dump_image(result.image)

        output.write_bytes(binary)
        map_path.write_text(result.map_text, encoding="utf-8", newline="\n")
        dump_path.write_text(dump, encoding="utf-8", newline="\n")
        debug_path.write_text(result.debug_json(), encoding="utf-8", newline="\n")

        sys.stderr.write(f"linked {len(objects)} objects: {len(binary)} bytes -> {output}\n")

        return 0
    except (OSError, ValueError) as error:
        sys.stderr.write(f"ошибка: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
