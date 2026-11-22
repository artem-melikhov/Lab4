import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from isa import MASK32, Opcode, u32

NAME = r"[A-Za-z_][A-Za-z0-9_]*"
UNSIGNED = r"(?:0x[0-9A-Fa-f]+|[0-9]+)"
QUOTED = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' """, re.VERBOSE)
ATOM = rf"(?:[+-]?{UNSIGNED}|'(?:\\.|[^'\\])*'|{NAME})"
EXPRESSION = re.compile(rf"({ATOM})(?:\s*([+-])\s*({UNSIGNED}))?")

REGISTERS = {f"r{i}": i for i in range(16)} | {"sp": 14, "ra": 15}
PSEUDOS = {"li", "la", "mov", "j", "call", "ret", "push", "pop"}
DIRECTIVES = {
    "text",
    "data",
    "bss",
    "byte",
    "word",
    "asciz",
    "space",
    "align",
    "org",
    "equ",
    "global",
    "extern",
    "macro",
    "endm",
    "if",
    "else",
    "endif",
}
RESERVED = {op.name.lower() for op in Opcode} | PSEUDOS | REGISTERS.keys() | DIRECTIVES
MAX_EXPANDED_LINES = 100000


@dataclass(frozen=True)
class SourceLine:
    text: str
    file: str
    line: int
    expansion: tuple[str, ...] = ()
    constants: Mapping[str, int] = field(default_factory=dict, repr=False, compare=False)

    def describe(self) -> str:
        via = " via " + " -> ".join(self.expansion) if self.expansion else ""

        return f"{self.file}:{self.line}{via}"


class AssemblyError(ValueError):
    def __init__(self, message: str, line: SourceLine | None = None) -> None:
        super().__init__(f"{line.describe()}: {message}" if line is not None else message)


def head_tail(text: str) -> tuple[str, str]:
    parts = text.split(None, 1)

    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""

    return parts[0], parts[1]


def strip_comment(text: str) -> str:
    quote = ""
    escaped = False

    for index, char in enumerate(text):
        if escaped:
            escaped = False
        elif quote:
            if char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
        elif char == ";":
            return text[:index].strip()

    if quote:
        raise ValueError("незакрытый литерал")

    return text.strip()


def split_operands(text: str) -> tuple[str, ...]:
    if not text.strip():
        return ()

    masked = QUOTED.sub(lambda match: " " * len(match[0]), text)
    stack: list[str] = []
    start = 0
    result = []

    for index, char in enumerate(masked):
        if char in "([":
            stack.append(char)
        elif char in ")]":
            if not stack or stack.pop() != {")": "(", "]": "["}[char]:
                raise ValueError("несогласованные скобки в операндах")
        elif char == "," and not stack:
            result.append(text[start:index].strip())
            start = index + 1

    if stack:
        raise ValueError("несогласованные скобки в операндах")

    result.append(text[start:].strip())
    if not all(result):
        raise ValueError("пустой операнд")

    return tuple(result)


def literal(token: str, quote: str) -> bytes:
    if len(token) < 2 or token[0] != quote or token[-1] != quote:
        raise ValueError("требуется литерал в кавычках")

    result = bytearray()
    index = 1
    escapes = {"n": 10, "r": 13, "t": 9, "0": 0, "\\": 92, '"': 34, "'": 39}

    while index < len(token) - 1:
        char = token[index]
        index += 1

        if char == "\\":
            if index >= len(token) - 1:
                raise ValueError("незавершённая escape-последовательность")

            escape = token[index]
            index += 1

            if escape == "x":
                digits = token[index : index + 2]
                if len(digits) != 2 or re.fullmatch(r"[0-9A-Fa-f]{2}", digits) is None:
                    raise ValueError("некорректная escape-последовательность hex")

                result.append(int(digits, 16))
                index += 2
            elif escape in escapes:
                result.append(escapes[escape])
            else:
                raise ValueError("неизвестная escape-последовательность")
        elif char == quote or not 32 <= ord(char) <= 126:
            raise ValueError(
                "литерал должен содержать печатные символы ASCII или escape-последовательности"
            )
        else:
            result.append(ord(char))

    if quote == "'" and len(result) != 1:
        raise ValueError("символьный литерал должен содержать один байт")

    return bytes(result)


def integer(text: str) -> int:
    sign = -1 if text.startswith("-") else 1
    number = text.removeprefix("-").removeprefix("+")

    return sign * int(number, 16 if number.startswith("0x") else 10)


def word_value(value: int) -> int:
    if not -(1 << 31) <= value <= MASK32:
        raise ValueError("значение вне 32-битного диапазона")

    return u32(value)


@dataclass(frozen=True)
class Expression:
    value: int
    symbol: str | None = None
    part: str | None = None


def expression(text: str, constants: Mapping[str, int]) -> Expression:
    text = text.strip()
    part = None
    wrapped = re.fullmatch(r"%(hi|lo)\((.*)\)", text)

    if wrapped:
        part, text = wrapped.groups()
        text = text.strip()

    match = EXPRESSION.fullmatch(text)
    if match is None:
        raise ValueError("неподдерживаемое выражение")

    atom, sign, suffix = match.groups()
    addend = 0

    if suffix:
        addend = integer(suffix)
        if sign == "-":
            addend = -addend

    symbol = None
    if atom.startswith("'"):
        value = literal(atom, "'")[0]
    elif re.fullmatch(NAME, atom):
        if atom not in constants:
            symbol = atom
            value = 0
        else:
            value = constants[atom]
    else:
        value = integer(atom)

    value += addend
    if part is not None and symbol is None:
        bits = word_value(value)
        value = bits >> 16 if part == "hi" else bits & 0xFFFF
        part = None

    return Expression(value, symbol, part)


def constant(text: str, constants: Mapping[str, int]) -> int:
    result = expression(text, constants)
    if result.symbol is not None:
        raise ValueError("константа должна быть определена до использования")

    return result.value


def identifier(name: str, internal: bool = False) -> None:
    if re.fullmatch(NAME, name) is None or name in RESERVED:
        raise ValueError(f"недопустимое или зарезервированное имя: {name}")
    if name.startswith("__macro_") and not internal:
        raise ValueError("зарезервированный префикс локальных символов макроса")


@dataclass(frozen=True)
class Macro:
    parameters: tuple[str, ...]
    body: tuple[SourceLine, ...]


class Preprocessor:
    def __init__(self) -> None:
        self.constants: dict[str, int] = {}
        self.macros: dict[str, Macro] = {}
        self.lines: list[SourceLine] = []
        self.serial = 0

    def process(self, source: str, filename: str) -> list[SourceLine]:
        lines = []

        for number, text in enumerate(source.splitlines(), 1):
            line = SourceLine(text, filename, number)

            try:
                text = strip_comment(text)
                outside = QUOTED.sub("", text)
                if re.search(r"\b__macro_", outside):
                    raise ValueError("зарезервированный префикс локальных символов макроса")
            except ValueError as error:
                raise AssemblyError(str(error), line) from error

            lines.append(replace(line, text=text))

        self._expand(lines, 0, 0)

        return self.lines

    def _substitute(self, line: SourceLine, arguments: Mapping[str, str], serial: int) -> str:
        def replace_token(match: re.Match[str]) -> str:
            parameter, local = match.groups()
            if local is not None:
                return f"__macro_{serial}_{local}"
            if parameter not in arguments:
                raise ValueError(f"неизвестный параметр макроса: {parameter}")

            return arguments[parameter]

        pattern = re.compile(rf"\\({NAME})|%%({NAME})")
        result: list[str] = []
        start = 0

        for match in QUOTED.finditer(line.text):
            outside = line.text[start : match.start()]
            result.append(pattern.sub(replace_token, outside))
            result.append(match[0])
            start = match.end()

        result.append(pattern.sub(replace_token, line.text[start:]))

        return "".join(result)

    def _expand(self, lines: list[SourceLine], depth: int, base_conditions: int) -> None:
        active = True
        conditions: list[tuple[bool, bool, bool]] = []
        index = 0

        while index < len(lines):
            line = lines[index]
            index += 1
            head, tail = head_tail(line.text)
            if not head:
                continue

            try:
                if head == ".if":
                    if base_conditions + len(conditions) >= 32:
                        raise ValueError("превышен предел вложенности условий")

                    selected = bool(constant(tail, self.constants)) if active else False
                    conditions.append((active, selected, False))
                    active = active and selected

                elif head in {".else", ".endif"}:
                    if tail or not conditions:
                        raise ValueError("условная директива без парной директивы")

                    parent, selected, seen_else = conditions.pop()
                    if head == ".else":
                        if seen_else:
                            raise ValueError("повторная директива else")
                        conditions.append((parent, selected, True))
                        active = parent and not selected
                    else:
                        active = parent

                elif head == ".macro":
                    body = []

                    while index < len(lines) and head_tail(lines[index].text)[0] != ".endm":
                        if head_tail(lines[index].text)[0] == ".macro":
                            raise ValueError("вложенное определение макроса")
                        body.append(lines[index])
                        index += 1

                    if index == len(lines) or head_tail(lines[index].text)[1]:
                        raise ValueError("директива endm отсутствует или указана неверно")

                    index += 1
                    if active:
                        name, parameters = head_tail(tail)
                        identifier(name)
                        if name in self.constants or name in self.macros:
                            raise ValueError("повторное определение макроса или константы")

                        params = split_operands(parameters)
                        if len(set(params)) != len(params) or any(
                            re.fullmatch(NAME, p) is None for p in params
                        ):
                            raise ValueError("недопустимые параметры макроса")

                        self.macros[name] = Macro(params, tuple(body))

                elif head == ".endm":
                    raise ValueError("директива endm без macro")

                elif active:
                    if head == ".equ":
                        arguments = split_operands(tail)
                        if len(arguments) != 2:
                            raise ValueError("для equ требуются имя и значение")

                        name, value = arguments
                        identifier(name)
                        if name in self.constants or name in self.macros:
                            raise ValueError("повторное определение макроса или константы")

                        constant_value = constant(value, self.constants)

                        # Предыдущие строки должны сохранить прежние значения констант
                        self.constants = self.constants.copy()
                        self.constants[name] = constant_value

                    elif head in self.macros:
                        if depth >= 32:
                            raise ValueError("превышен предел глубины раскрытия макросов")

                        macro = self.macros[head]
                        arguments = split_operands(tail)
                        if len(arguments) != len(macro.parameters):
                            raise ValueError("неверное число аргументов макроса")

                        values = dict(zip(macro.parameters, arguments, strict=True))
                        self.serial += 1
                        expanded = []

                        for item in macro.body:
                            nested = replace(
                                item, expansion=(*line.expansion, f"{head}@{line.file}:{line.line}")
                            )

                            try:
                                text = self._substitute(nested, values, self.serial)
                            except ValueError as error:
                                raise AssemblyError(str(error), nested) from error

                            expanded.append(replace(nested, text=text))

                        self._expand(expanded, depth + 1, base_conditions + len(conditions))
                    else:
                        if re.search(rf"%%{NAME}|\\{NAME}", QUOTED.sub("", line.text)):
                            raise ValueError("ссылка на локальный символ вне макроса")
                        if len(self.lines) >= MAX_EXPANDED_LINES:
                            raise ValueError("превышен предел числа строк после раскрытия макросов")

                        self.lines.append(replace(line, constants=self.constants))

            except AssemblyError:
                raise
            except ValueError as error:
                raise AssemblyError(str(error), line) from error

        if conditions:
            raise AssemblyError("отсутствует endif", lines[-1] if lines else None)
