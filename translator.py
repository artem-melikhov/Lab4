import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TypedDict, cast

from isa import MASK32, MEMORY_OPS, Instruction, Opcode, encode, instruction_format
from preprocessor import (
    NAME,
    REGISTERS,
    AssemblyError,
    Expression,
    Preprocessor,
    SourceLine,
    constant,
    expression,
    head_tail,
    identifier,
    literal,
    split_operands,
    word_value,
)

SECTIONS = (".text", ".data", ".bss")
RELOCATION_KINDS = {"ABS32", "HI16", "LO16", "PCREL16"}
OPCODES = {opcode.name.lower(): opcode for opcode in Opcode}


@dataclass
class Section:
    size: int = 0
    alignment: int = 1
    data: bytes = b""


@dataclass
class Symbol:
    section: str | None
    offset: int
    binding: str = "local"


@dataclass(frozen=True)
class Relocation:
    section: str
    offset: int
    kind: str
    symbol: str | None
    addend: int
    space: str | None


class SourcePosition(TypedDict):
    section: str
    offset: int
    file: str
    line: int
    expansion: list[str]


class ExpandedLine(TypedDict):
    text: str
    file: str
    line: int
    expansion: list[str]


class SerializedSection(TypedDict):
    size: int
    alignment: int
    hex: str


class SerializedSymbol(TypedDict):
    section: str | None
    offset: int
    binding: str


class SerializedRelocation(TypedDict):
    section: str
    offset: int
    kind: str
    symbol: str | None
    addend: int
    space: str | None


class SerializedObject(TypedDict):
    source: str
    sections: dict[str, SerializedSection]
    symbols: dict[str, SerializedSymbol]
    relocations: list[SerializedRelocation]
    source_map: list[SourcePosition]
    expanded: list[ExpandedLine]


@dataclass
class ObjectFile:
    source: str
    sections: dict[str, Section]
    symbols: dict[str, Symbol]
    relocations: list[Relocation] = field(default_factory=list)
    source_map: list[SourcePosition] = field(default_factory=list)
    expanded: list[ExpandedLine] = field(default_factory=list)

    def validate(self) -> None:
        if set(self.sections) != set(SECTIONS):
            raise ValueError("объектный файл должен содержать секции text/data/bss")

        for name, section in self.sections.items():
            if not 0 <= section.size <= MASK32:
                raise ValueError("размер секции выходит за диапазон uint32")

            alignment = section.alignment
            if not 0 < alignment <= MASK32 or (alignment & (alignment - 1)):
                raise ValueError("недопустимое выравнивание секции")
            if name == ".text" and (section.size % 4 or alignment < 4):
                raise ValueError("нарушено выравнивание секции text")
            if len(section.data) != (0 if name == ".bss" else section.size):
                raise ValueError("размер содержимого секции отличается от объявленного")

        for name, symbol in self.symbols.items():
            identifier(name, internal=True)
            if symbol.binding == "extern":
                if symbol.section is not None or symbol.offset:
                    raise ValueError("внешний символ не должен содержать адрес")
            elif symbol.binding not in {"local", "global"} or symbol.section not in self.sections:
                raise ValueError("недопустимая область видимости символа или секция")
            elif symbol.section is not None:
                if not 0 <= symbol.offset <= self.sections[symbol.section].size:
                    raise ValueError("символ находится за границами секции")
                if symbol.section == ".text" and symbol.offset % 4:
                    raise ValueError("адрес символа в секции text не кратен 4")

        for relocation in self.relocations:
            if (
                relocation.section not in {".text", ".data"}
                or relocation.kind not in RELOCATION_KINDS
            ):
                raise ValueError("недопустимая секция или вид релокации")
            if (
                relocation.offset % 4
                or not 0 <= relocation.offset <= self.sections[relocation.section].size - 4
            ):
                raise ValueError("релокация должна указывать на выровненное слово внутри секции")
            if relocation.symbol is None:
                if relocation.kind != "PCREL16":
                    raise ValueError(
                        "абсолютный числовой адрес допускается только для релокации относительно PC"
                    )
            elif relocation.symbol not in self.symbols:
                raise ValueError("символ релокации не определён")
            if relocation.space not in {None, "pmem", "dmem"}:
                raise ValueError("недопустимое пространство адресов релокации")

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "sections": {
                name: {
                    "size": section.size,
                    "alignment": section.alignment,
                    "hex": section.data.hex(" "),
                }
                for name, section in self.sections.items()
            },
            "symbols": {name: asdict(symbol) for name, symbol in self.symbols.items()},
            "relocations": [asdict(relocation) for relocation in self.relocations],
            "source_map": self.source_map,
            "expanded": self.expanded,
        }

    def to_json(self) -> str:
        self.validate()

        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> "ObjectFile":
        raw = cast(SerializedObject, json.loads(text))

        try:
            sections = {}

            for name, value in raw["sections"].items():
                data = bytes.fromhex(value["hex"])
                sections[name] = Section(value["size"], value["alignment"], data)

            symbols = {}

            for name, symbol in raw["symbols"].items():
                symbols[name] = Symbol(**symbol)

            relocations = []

            for relocation in raw["relocations"]:
                relocations.append(Relocation(**relocation))

            result = cls(
                source=raw["source"],
                sections=sections,
                symbols=symbols,
                relocations=relocations,
                source_map=raw["source_map"],
                expanded=raw["expanded"],
            )

            result.validate()

            return result
        except (KeyError, TypeError) as error:
            raise ValueError("некорректная структура объектного файла") from error


@dataclass(frozen=True)
class Statement:
    mnemonic: str
    arguments: tuple[str, ...]


@dataclass(frozen=True)
class Item:
    section: str
    offset: int
    statement: Statement
    line: SourceLine


def arity(arguments: tuple[str, ...], count: int) -> None:
    if len(arguments) != count:
        raise ValueError(f"ожидалось операндов: {count}")


def register(text: str) -> int:
    if text not in REGISTERS:
        raise ValueError(f"неизвестный регистр: {text}")

    return REGISTERS[text]


def expand_pseudo(statement: Statement, line: SourceLine) -> list[Statement]:
    name, args = statement.mnemonic, statement.arguments

    if name in {"li", "la"}:
        arity(args, 2)
        register(args[0])

        if name == "li":
            bits = word_value(constant(args[1], line.constants))
            high, low = str(bits >> 16), str(bits & 0xFFFF)
        else:
            value = expression(args[1], line.constants)
            if value.symbol is None or value.part is not None:
                raise ValueError("для la требуется адрес символа")

            high, low = f"%hi({args[1]})", f"%lo({args[1]})"

        return [Statement("lui", (args[0], high)), Statement("ori", (args[0], args[0], low))]

    if name == "mov":
        arity(args, 2)
        return [Statement("or", (*args, "r0"))]

    if name in {"j", "call"}:
        arity(args, 1)
        return [Statement("jal", ("r0" if name == "j" else "ra", args[0]))]

    if name == "ret":
        arity(args, 0)
        return [Statement("jalr", ("r0", "ra", "0"))]

    if name in {"push", "pop"}:
        arity(args, 1)
        if register(args[0]) == 14:
            raise ValueError("push/pop для sp не поддерживается")

        if name == "push":
            return [Statement("addi", ("sp", "sp", "-4")), Statement("stw", (args[0], "[sp]"))]
        return [Statement("ldw", (args[0], "[sp]")), Statement("addi", ("sp", "sp", "4"))]

    if name not in OPCODES:
        raise ValueError(f"неизвестная инструкция: {name}")

    return [statement]


class Assembler:
    def __init__(self) -> None:
        self.preprocessor = Preprocessor()
        self.object = ObjectFile(
            "", {name: Section(alignment=4 if name == ".text" else 1) for name in SECTIONS}, {}
        )
        self.items: list[Item] = []
        self.current: str | None = None
        self.exports: dict[str, SourceLine] = {}

    def _section(self) -> tuple[str, Section]:
        if self.current is None:
            raise ValueError("перед содержимым необходимо выбрать секцию")

        return self.current, self.object.sections[self.current]

    def _reserve(self, amount: int) -> int:
        _, section = self._section()

        if amount < 0 or section.size + amount > MASK32:
            raise ValueError("размер секции выходит за диапазон uint32")

        offset = section.size
        section.size += amount

        return offset

    def _name(self, name: str) -> None:
        identifier(name, internal=True)
        if name in self.preprocessor.constants or name in self.preprocessor.macros:
            raise ValueError("имя символа уже используется для макроса или константы")

    def _first_line(self, line: SourceLine) -> None:
        if line.text.endswith(":"):
            name = line.text[:-1].strip()
            self._name(name)
            if name in self.object.symbols:
                raise ValueError("метка уже определена или импортирована")

            section_name, section = self._section()
            self.object.symbols[name] = Symbol(section_name, section.size)
            return

        head, tail = head_tail(line.text)
        args = split_operands(tail)

        if head in SECTIONS:
            arity(args, 0)
            self.current = head
            return

        if head in {".global", ".extern"}:
            if not args:
                raise ValueError("в объявлении символа необходимо указать имя")

            for name in args:
                self._name(name)
                if name.startswith("__macro_"):
                    raise ValueError(
                        "локальные символы макроса нельзя экспортировать или импортировать"
                    )

                if head == ".global":
                    if (
                        name in self.object.symbols
                        and self.object.symbols[name].binding == "extern"
                    ):
                        raise ValueError("символ не может одновременно быть global и extern")

                    self.exports[name] = line
                else:
                    if name in self.exports or (
                        name in self.object.symbols
                        and self.object.symbols[name].binding != "extern"
                    ):
                        raise ValueError("символ уже определён или экспортирован")

                    self.object.symbols[name] = Symbol(None, 0, "extern")
            return

        section_name, section = self._section()

        if head in {".org", ".align", ".space"}:
            arity(args, 1)
            value = constant(args[0], line.constants)
            if not 0 <= value <= MASK32:
                raise ValueError("параметр размещения выходит за диапазон uint32")

            if head == ".align":
                if value == 0 or (value & (value - 1)) or (section_name == ".text" and value < 4):
                    raise ValueError("выравнивание должно быть допустимой степенью двойки")

                section.alignment = max(section.alignment, value)
                self._reserve((-section.size) % value)
            elif head == ".org":
                if value < section.size or (section_name == ".text" and value % 4):
                    raise ValueError("org не может уменьшать адрес или нарушать выравнивание text")

                self._reserve(value - section.size)
            else:
                if section_name == ".text":
                    raise ValueError("space разрешена только в секциях data/bss")

                self._reserve(value)
            return

        statement = Statement(head, args)

        if head in {".byte", ".word", ".asciz"}:
            if section_name != ".data":
                raise ValueError("начальные данные разрешены только в секции data")
            if not args:
                raise ValueError("для директивы данных необходимы операнды")

            if head == ".word":
                if section.size % 4:
                    raise ValueError("для word требуется явное выравнивание")

                section.alignment = max(section.alignment, 4)

            if head == ".asciz":
                arity(args, 1)
                size = len(literal(args[0], '"')) + 1
            else:
                size = len(args) * (4 if head == ".word" else 1)

            self.items.append(Item(section_name, self._reserve(size), statement, line))
        else:
            if section_name != ".text":
                raise ValueError("инструкции разрешены только в секции text")

            for real in expand_pseudo(statement, line):
                self.items.append(Item(section_name, self._reserve(4), real, line))

    def _reference(
        self, value: Expression, kind: str, item: Item, offset: int, space: str | None = None
    ) -> int:
        if value.symbol is None:
            if kind not in {"PCREL16"} or not 0 <= value.value <= MASK32:
                raise ValueError(
                    "недопустимый абсолютный адрес перехода: адрес должен быть кратен 4"
                )
        else:
            if value.symbol not in self.object.symbols:
                raise ValueError(f"символ не определён (объявите extern): {value.symbol}")

            symbol = self.object.symbols[value.symbol]
            actual = (
                None
                if symbol.section is None
                else ("pmem" if symbol.section == ".text" else "dmem")
            )

            if space is not None and actual is not None and space != actual:
                raise ValueError("адрес перехода должен находиться в секции text")
            space = space or actual

        if not -MASK32 <= value.value <= MASK32:
            raise ValueError("добавка релокации выходит за диапазон адресов")
        if kind == "PCREL16" and value.value % 4:
            raise ValueError("добавка адреса перехода должна быть кратна 4")

        self.object.relocations.append(
            Relocation(item.section, offset, kind, value.symbol, value.value, space)
        )

        return 0

    def _immediate(self, text: str, item: Item, part: str | None = None) -> int:
        value = expression(text, item.line.constants)

        if value.symbol is None:
            return value.value
        if part is None or value.part != part:
            raise ValueError("требуется константа или соответствующая релокация hi/lo")

        return self._reference(value, "HI16" if part == "hi" else "LO16", item, item.offset)

    def _instruction(self, item: Item) -> int:
        opcode = OPCODES[item.statement.mnemonic]
        args = item.statement.arguments
        format_name = instruction_format(opcode)

        if format_name == "no_operands":
            expected = 0
        elif opcode in MEMORY_OPS or format_name in {"upper_immediate", "jump", "port"}:
            expected = 2
        else:
            expected = 3

        arity(args, expected)

        if format_name == "no_operands":
            return encode(Instruction(opcode))

        reg1 = register(args[0])
        if format_name == "register":
            return encode(Instruction(opcode, reg1, register(args[1]), register(args[2])))

        if format_name in {"branch", "jump"}:
            value = expression(args[-1], item.line.constants)
            if value.part is not None:
                raise ValueError("требуется адрес перехода без hi/lo")

            self._reference(value, "PCREL16", item, item.offset, "pmem")
            reg2 = 0
            if format_name == "branch":
                reg2 = register(args[1])

            return encode(Instruction(opcode, reg1=reg1, reg2=reg2))

        if format_name == "upper_immediate":
            return encode(Instruction(opcode, reg1=reg1, imm=self._immediate(args[1], item, "hi")))

        if format_name == "port":
            return encode(Instruction(opcode, reg1=reg1, imm=self._immediate(args[1], item)))

        if opcode in MEMORY_OPS:
            match = re.fullmatch(rf"\[\s*({NAME})\s*(?:([+-])\s*(.+))?\]", args[1])
            if match is None:
                raise ValueError("недопустимый операнд памяти")

            base, sign, displacement = match.groups()
            immediate = constant(displacement, item.line.constants) if displacement else 0
            if sign == "-":
                immediate = -immediate
            reg2 = register(base)
        else:
            reg2 = register(args[1])
            immediate = self._immediate(args[2], item, "lo" if opcode == Opcode.ORI else None)

        return encode(Instruction(opcode, reg1=reg1, reg2=reg2, imm=immediate))

    def _payload(self, item: Item) -> bytes:
        head, args = item.statement.mnemonic, item.statement.arguments

        if head == ".asciz":
            return literal(args[0], '"') + b"\x00"

        if head in {".byte", ".word"}:
            payload = bytearray()
            width = 1 if head == ".byte" else 4

            for text in args:
                value = expression(text, item.line.constants)
                if value.symbol is not None:
                    if width != 4 or value.part is not None:
                        raise ValueError(
                            "для адреса символа в данных требуется релокация word без hi/lo"
                        )

                    self._reference(value, "ABS32", item, item.offset + len(payload))
                    number = 0
                else:
                    number = value.value
                    if width == 4:
                        number = word_value(number)
                    elif not -128 <= number <= 255:
                        raise ValueError("значение byte вне диапазона")

                payload.extend((number & ((1 << (8 * width)) - 1)).to_bytes(width, "little"))

            return bytes(payload)

        word = self._instruction(item)
        self.object.source_map.append(
            {
                "section": item.section,
                "offset": item.offset,
                "file": item.line.file,
                "line": item.line.line,
                "expansion": list(item.line.expansion),
            }
        )

        return word.to_bytes(4, "little")

    def assemble(self, source: str, filename: str) -> ObjectFile:
        lines = self.preprocessor.process(source, filename)
        self.object.source = filename
        self.object.expanded = [
            {
                "text": line.text,
                "file": line.file,
                "line": line.line,
                "expansion": list(line.expansion),
            }
            for line in lines
        ]

        for line in lines:
            try:
                self._first_line(line)
            except ValueError as error:
                raise AssemblyError(str(error), line) from error

        for name, line in self.exports.items():
            if name not in self.object.symbols or self.object.symbols[name].binding == "extern":
                raise AssemblyError(f"для символа global нет локального определения: {name}", line)

            self.object.symbols[name].binding = "global"

        buffers = {
            name: bytearray(section.size)
            for name, section in self.object.sections.items()
            if name != ".bss"
        }

        for item in self.items:
            try:
                payload = self._payload(item)
            except ValueError as error:
                raise AssemblyError(str(error), item.line) from error

            buffers[item.section][item.offset : item.offset + len(payload)] = payload

        for name, buffer in buffers.items():
            self.object.sections[name].data = bytes(buffer)

        self.object.validate()

        return self.object


def assemble(source: str, filename: str = "<string>") -> ObjectFile:
    return Assembler().assemble(source, filename)


def main() -> int:
    parser = argparse.ArgumentParser()

    subparsers = parser.add_subparsers(dest="command", required=True)
    command = subparsers.add_parser("assemble")

    command.add_argument("source", type=Path)
    command.add_argument("-o", "--output", type=Path, required=True)

    args = parser.parse_args()

    try:
        result = assemble(args.source.read_text(encoding="utf-8"), str(args.source))
        args.output.write_text(result.to_json(), encoding="utf-8", newline="\n")

        sys.stderr.write(f"assembled {args.source}: {len(result.relocations)} relocations\n")

        return 0
    except (OSError, ValueError) as error:
        sys.stderr.write(f"ошибка: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
