from dataclasses import dataclass, replace
from enum import IntEnum, StrEnum

from image import ProgramImage
from isa import signed, u32


class StopReason(StrEnum):
    HALT = "halt"
    INPUT_EXHAUSTED = "input_exhausted"
    TICK_LIMIT = "tick_limit"
    MODEL_ERROR = "model_error"


class MachineFault(Exception):
    def __init__(self, detail: str, stop_reason: StopReason = StopReason.MODEL_ERROR) -> None:
        super().__init__(detail)
        self.detail = detail
        self.stop_reason = stop_reason


class AluOp(IntEnum):
    ADD = 0
    ADC = 1
    SUB = 2
    SBC = 3
    MUL = 4
    DIV = 5
    DIVU = 6
    REM = 7
    REMU = 8
    AND = 9
    OR = 10
    XOR = 11
    SHL = 12
    SHR = 13
    SAR = 14
    SLT = 15
    SLTU = 16
    PASS_B = 17


@dataclass(frozen=True)
class AluResult:
    value: int
    carry: int
    zero: int


def alu(operation: AluOp, a: int, b: int, carry: int = 0) -> AluResult:
    a, b = u32(a), u32(b)
    if carry not in {0, 1}:
        raise ValueError("carry должен быть равен 0 или 1")
    result_carry = carry
    if operation in {AluOp.ADD, AluOp.ADC}:
        value = a + b + (carry if operation == AluOp.ADC else 0)
        result_carry = int(value >= (1 << 32))
    elif operation in {AluOp.SUB, AluOp.SBC}:
        subtrahend = b + (1 - carry if operation == AluOp.SBC else 0)
        value = a - subtrahend
        result_carry = int(a >= subtrahend)
    elif operation == AluOp.MUL:
        value = a * b
    elif operation in {AluOp.DIV, AluOp.DIVU, AluOp.REM, AluOp.REMU}:
        if b == 0:
            raise MachineFault("деление на ноль")
        if operation in {AluOp.DIV, AluOp.REM}:
            sa, sb = signed(a), signed(b)
            quotient = abs(sa) // abs(sb)
            if (sa < 0) != (sb < 0):
                quotient = -quotient
            value = quotient if operation == AluOp.DIV else sa - quotient * sb
        else:
            value = a // b if operation == AluOp.DIVU else a % b
    elif operation == AluOp.AND:
        value = a & b
    elif operation == AluOp.OR:
        value = a | b
    elif operation == AluOp.XOR:
        value = a ^ b
    elif operation == AluOp.SHL:
        value = a << (b & 31)
    elif operation == AluOp.SHR:
        value = a >> (b & 31)
    elif operation == AluOp.SAR:
        value = signed(a) >> (b & 31)
    elif operation == AluOp.SLT:
        value = int(signed(a) < signed(b))
    elif operation == AluOp.SLTU:
        value = int(a < b)
    elif operation == AluOp.PASS_B:
        value = b
    else:
        raise MachineFault("недопустимый микрокод")
    value = u32(value)
    return AluResult(value, result_carry, int(value == 0))


def compare(condition: int, a: int, b: int) -> bool:
    a, b = u32(a), u32(b)
    if condition == 0:
        return a == b
    if condition == 1:
        return a != b
    if condition == 2:
        return signed(a) < signed(b)
    if condition == 3:
        return a < b
    if condition == 4:
        return signed(a) >= signed(b)
    if condition == 5:
        return a >= b
    raise MachineFault("недопустимый микрокод")


class RegisterFile:
    def __init__(self) -> None:
        self._values = [0] * 16

    def read(self, index: int) -> int:
        if not 0 <= index < 16:
            raise ValueError("номер регистра вне диапазона")
        return self._values[index]

    def write(self, index: int, value: int) -> None:
        if not 0 <= index < 16:
            raise ValueError("номер регистра вне диапазона")
        if index:
            self._values[index] = u32(value)

    def snapshot(self) -> tuple[int, ...]:
        return tuple(self._values)


class Memory:
    def __init__(
        self, name: str, size: int, initial: bytes = b"", base: int = 0, readonly: bool = False
    ) -> None:
        if size < 0 or base < 0 or base + len(initial) > size:
            raise ValueError("недопустимые параметры инициализации памяти")
        self.name = name
        self.readonly = readonly
        self._data = bytearray(size)
        self._data[base : base + len(initial)] = initial

    def check(self, address: int, width: int) -> None:
        if width not in {1, 4}:
            raise MachineFault("размер обращения к памяти должен быть 1 или 4 байта")
        if address < 0 or address + width > len(self._data):
            raise MachineFault("обращение за границы памяти")
        if width == 4 and address % 4:
            raise MachineFault("адрес обращения к памяти не кратен 4")

    def read(self, address: int, width: int = 4) -> int:
        self.check(address, width)
        return int.from_bytes(self._data[address : address + width], "little")

    def write(self, address: int, value: int, width: int = 4) -> None:
        if self.readonly:
            raise MachineFault("запись в память только для чтения")
        self.check(address, width)
        self._data[address : address + width] = (value & ((1 << (8 * width)) - 1)).to_bytes(
            width, "little"
        )

    def snapshot(self) -> bytes:
        return bytes(self._data)


class StreamPorts:
    def __init__(self, input_bytes: bytes = b"") -> None:
        self.input_bytes = input_bytes
        self.position = 0
        self._output = bytearray()

    def peek(self, port: int) -> int:
        if port != 0:
            raise MachineFault("недопустимый порт")
        if self.position == len(self.input_bytes):
            raise MachineFault("входной поток исчерпан", StopReason.INPUT_EXHAUSTED)
        return self.input_bytes[self.position]

    def read(self, port: int) -> int:
        value = self.peek(port)
        self.position += 1
        return value

    def write(self, port: int, value: int) -> None:
        if port != 1:
            raise MachineFault("недопустимый порт")
        self._output.append(value & 0xFF)

    @property
    def output(self) -> bytes:
        return bytes(self._output)

    @property
    def remaining(self) -> bytes:
        return self.input_bytes[self.position :]


@dataclass
class DatapathRegisters:
    pc: int = 0
    pmar: int = 0
    pmdr: int = 0
    ir: int = 0
    a: int = 0
    b: int = 0
    r: int = 0
    c: int = 0
    z: int = 0
    dmar: int = 0
    dmdr: int = 0
    iodr: int = 0


@dataclass(frozen=True)
class MemoryAccess:
    name: str
    address: int
    width: int
    write: bool
    value: int


@dataclass(frozen=True)
class PortAccess:
    port: int
    write: bool
    value: int


@dataclass(frozen=True)
class DataPathEvent:
    alu_result: AluResult | None
    register_write: tuple[int, int] | None
    memory: tuple[MemoryAccess, ...]
    io: PortAccess | None


def _select(index: int, choices: tuple[int, ...]) -> int:
    if not 0 <= index < len(choices):
        raise MachineFault("недопустимый микрокод")
    return choices[index]


class DataPath:
    def __init__(
        self,
        image: ProgramImage,
        input_bytes: bytes = b"",
        pmem_size: int = 65536,
        dmem_size: int = 65536,
    ) -> None:
        if any(
            size % 4 or not minimum <= size <= 0xFFFFFFFC
            for size, minimum in ((pmem_size, 4), (dmem_size, 4096))
        ):
            raise ValueError("недопустимая конфигурация памяти")
        if image.text_base + len(image.text) > pmem_size:
            raise ValueError("секция text выходит за границы PMEM")
        if image.data_base + len(image.data) > dmem_size - 4096:
            raise ValueError("секция data занимает область стека или выходит за границы DMEM")
        if image.bss_size and image.bss_base + image.bss_size > dmem_size - 4096:
            raise ValueError("BSS занимает область стека или выходит за границы DMEM")
        self.pmem = Memory("pmem", pmem_size, image.text, image.text_base, readonly=True)
        self.dmem = Memory("dmem", dmem_size, image.data, image.data_base)
        self.registers = RegisterFile()
        self.registers.write(14, dmem_size)
        self.state = DatapathRegisters(pc=image.entry)
        self.ports = StreamPorts(input_bytes)

    @staticmethod
    def _check_signals(signals: dict[str, int]) -> None:
        pairs = (
            ("dm_rd", "dm_wr"),
            ("io_rd", "io_wr"),
            ("paddr_we", "pm_rd"),
            ("pm_rd", "ir_we"),
            ("daddr_we", "dm_rd"),
            ("daddr_we", "dm_wr"),
            ("rf_we", "dm_rd"),
            ("rf_we", "io_rd"),
            ("rf_we", "r_we"),
        )
        if any(signals.get(a) and signals.get(b) for a, b in pairs):
            raise MachineFault("недопустимый микрокод")
        flags = signals.get("flags_we", 0)
        if flags not in {0, 1, 3}:
            raise MachineFault("недопустимый микрокод")

    def apply(self, signals: dict[str, int]) -> DataPathEvent:
        """Исполнение одного такта по управляющим сигналам"""

        self._check_signals(signals)
        old = self.state
        new = replace(old)

        reg1, reg2, reg3 = (old.ir >> 20) & 15, (old.ir >> 16) & 15, (old.ir >> 12) & 15

        if signals.get("ab_we"):
            indices = (reg1, reg2, reg3, 0)
            new.a = self.registers.read(_select(signals.get("read_a", 0), indices))
            new.b = self.registers.read(_select(signals.get("read_b", 0), indices))

        result = None
        pc_from_r = signals.get("pc_sel", 0)
        active_alu = (
            signals.get("r_we")
            or signals.get("flags_we")
            or signals.get("daddr_we")
            or (signals.get("pc_we") and not pc_from_r)
        )
        if active_alu:
            left = _select(signals.get("alu_a", 0), (old.a, old.pc, 0))
            right = _select(
                signals.get("alu_b", 0),
                (old.b, signed(old.ir, 16), old.ir & 0xFFFF, 4, (old.ir & 0xFFFF) << 16, 0),
            )

            try:
                operation = AluOp(signals.get("alu_op", 0))
            except ValueError as error:
                raise MachineFault("недопустимый микрокод") from error

            result = alu(operation, left, right, old.c)

            if signals.get("r_we"):
                new.r = result.value
            flags = signals.get("flags_we", 0)
            if flags & 1:
                new.z = result.zero
            if flags & 2:
                new.c = result.carry
            if signals.get("daddr_we"):
                new.dmar = result.value

        if signals.get("pc_we"):
            if pc_from_r == 1:
                new.pc = old.r
                try:
                    self.pmem.check(new.pc, 4)
                except MachineFault as error:
                    raise MachineFault("недопустимый адрес перехода") from error
            elif pc_from_r == 0:
                if result is not None:
                    new.pc = result.value
            else:
                raise MachineFault("недопустимый микрокод")

        if signals.get("paddr_we"):
            new.pmar = u32(old.pc)
        if signals.get("ir_we"):
            new.ir = u32(old.pmdr)

        memory = []

        if signals.get("pm_rd"):
            new.pmdr = self.pmem.read(old.pmar)
            memory.append(MemoryAccess("pmem", old.pmar, 4, False, new.pmdr))

        width = 1 if signals.get("byte") else 4

        if signals.get("dm_rd"):
            new.dmdr = self.dmem.read(old.dmar, width)
            memory.append(MemoryAccess("dmem", old.dmar, width, False, new.dmdr))
        if signals.get("dm_wr"):
            self.dmem.check(old.dmar, width)
            memory.append(
                MemoryAccess("dmem", old.dmar, width, True, old.b & ((1 << (8 * width)) - 1))
            )

        io = None
        port = old.ir & 0xFFFF
        if signals.get("io_rd"):
            new.iodr = self.ports.peek(port)
            io = PortAccess(port, False, new.iodr)
        if signals.get("io_wr"):
            if port != 1:
                raise MachineFault("недопустимый порт")
            io = PortAccess(port, True, old.b & 0xFF)

        register_write = None
        if signals.get("rf_we"):
            value = _select(signals.get("wb_sel", 0), (old.r, old.dmdr, old.pc, old.iodr))
            if reg1:
                register_write = (reg1, u32(value))

        # Применяем подготовленные изменения
        if signals.get("dm_wr"):
            self.dmem.write(old.dmar, old.b, width)
        if io is not None:
            if io.write:
                self.ports.write(io.port, io.value)
            else:
                self.ports.read(io.port)
        if register_write is not None:
            self.registers.write(*register_write)

        self.state = new

        return DataPathEvent(result, register_write, tuple(memory), io)
