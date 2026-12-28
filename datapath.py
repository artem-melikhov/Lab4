from dataclasses import dataclass, replace
from enum import StrEnum

from image import ProgramImage
from isa import signed, u32
from microcode import AluA, AluB, AluOp, MicroInstruction, ReadA, ReadB, Signal, Writeback, select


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
    else:
        raise MachineFault("недопустимый микрокод")
    value = u32(value)
    return AluResult(value, result_carry, int(value == 0))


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
    ir: int = 0
    c: int = 0
    z: int = 0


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

    def signal_read(self, source: ReadA | ReadB) -> int:
        ir = self.state.ir
        index = (ir >> 20, ir >> 16, ir >> 12)[source.value] & 15
        return self.registers.read(index)

    def signal_alu(
        self, select_a: AluA, select_b: AluB, op: AluOp, rf1: int, rf2: int
    ) -> AluResult:
        state = self.state
        imm = state.ir & 0xFFFF
        left = (rf1, state.pc)[select_a.value]
        right = (rf2, signed(imm, 16), imm, 4, imm << 16)[select_b.value]
        return alu(op, left, right, state.c)

    def signal_latch_pc(
        self, new: DatapathRegisters, value: int, signals: MicroInstruction
    ) -> None:
        # PC + 4 может указывать за последнее слово до следующей выборки.
        sequential = AluA.PC in signals and AluB.FOUR in signals and AluOp.ADD in signals
        if not sequential:
            try:
                self.pmem.check(value, 4)
            except MachineFault as error:
                raise MachineFault("недопустимый адрес перехода") from error
        new.pc = value

    def apply(self, signals: MicroInstruction) -> DataPathEvent:
        """Линии действуют в одном такте. Источники читаются до записи."""
        old = self.state
        new = replace(old)
        rf1 = self.signal_read(select(signals, ReadA)) if AluA.RF1 in signals else 0
        read_b = AluB.RF2 in signals or Signal.DM_WR in signals or Signal.IO_WR in signals
        rf2 = self.signal_read(select(signals, ReadB)) if read_b else 0
        result = None
        value = 0
        op = next((line for line in signals if isinstance(line, AluOp)), None)
        if op is not None:
            result = self.signal_alu(select(signals, AluA), select(signals, AluB), op, rf1, rf2)
            value = result.value
            if Signal.Z_WE in signals:
                new.z = result.zero
            if Signal.C_WE in signals:
                new.c = result.carry
            if Signal.PC_WE in signals:
                self.signal_latch_pc(new, value, signals)

        memory = []
        if Signal.PM_RD in signals:
            instruction = self.pmem.read(old.pc)
            memory.append(MemoryAccess("pmem", old.pc, 4, False, instruction))
            if Signal.IR_WE in signals:
                new.ir = instruction

        width = 1 if Signal.BYTE in signals else 4
        data = 0
        if Signal.DM_RD in signals:
            data = self.dmem.read(value, width)
            memory.append(MemoryAccess("dmem", value, width, False, data))
        if Signal.DM_WR in signals:
            self.dmem.check(value, width)
            memory.append(MemoryAccess("dmem", value, width, True, rf2 & ((1 << (8 * width)) - 1)))

        io = None
        port = old.ir & 0xFFFF
        if Signal.IO_RD in signals:
            io = PortAccess(port, False, self.ports.peek(port))
        if Signal.IO_WR in signals:
            if port != 1:
                raise MachineFault("недопустимый порт")
            io = PortAccess(port, True, rf2 & 0xFF)

        register_write = None
        destination = (old.ir >> 20) & 15
        if Signal.RF_WE in signals and destination:
            writeback = (value, data, old.pc, io.value if io else 0)[
                select(signals, Writeback).value
            ]
            register_write = (destination, u32(writeback))

        # Фиксируем изменения после проверки всех входов.
        if Signal.DM_WR in signals:
            self.dmem.write(value, rf2, width)
        if io is not None:
            if io.write:
                self.ports.write(io.port, io.value)
            else:
                self.ports.read(io.port)
        if register_write is not None:
            self.registers.write(*register_write)
        self.state = new
        return DataPathEvent(result, register_write, tuple(memory), io)
