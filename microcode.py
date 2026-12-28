from dataclasses import dataclass
from enum import Enum, auto

from isa import Opcode

ROM_SIZE = 256
TRAP_ADDR = 0x0B


class Signal(Enum):
    """Линия активна, если она есть в списке текущего такта."""

    IF_Z = auto()
    IF_NZ = auto()
    Z_WE = auto()
    C_WE = auto()
    RF_WE = auto()
    PC_WE = auto()
    PM_RD = auto()
    IR_WE = auto()
    DM_RD = auto()
    DM_WR = auto()
    BYTE = auto()
    IO_RD = auto()
    IO_WR = auto()
    HALT = auto()
    TRAP = auto()


class MpcSel(Enum):
    DISPATCH = 0
    FETCH = 1
    NEXT = 2
    JUMP = 3
    HOLD = 4


class ReadA(Enum):
    REG1 = 0
    REG2 = 1
    REG3 = 2


class ReadB(Enum):
    REG1 = 0
    REG2 = 1
    REG3 = 2


class AluA(Enum):
    RF1 = 0
    PC = 1


class AluB(Enum):
    RF2 = 0
    SIMM16 = 1
    UIMM16 = 2
    FOUR = 3
    HI16 = 4


class Writeback(Enum):
    ALU = 0
    DMEM = 1
    PC = 2
    INPUT = 3


class AluOp(Enum):
    ADD = auto()
    ADC = auto()
    SUB = auto()
    SBC = auto()
    MUL = auto()
    DIV = auto()
    DIVU = auto()
    REM = auto()
    REMU = auto()
    AND = auto()
    OR = auto()
    XOR = auto()
    SHL = auto()
    SHR = auto()
    SAR = auto()
    SLT = auto()
    SLTU = auto()


@dataclass(frozen=True)
class NextAddr:
    address: int


type ControlSignal = Signal | MpcSel | NextAddr | ReadA | ReadB | AluA | AluB | AluOp | Writeback
type MicroInstruction = list[ControlSignal]


def select[T](signals: MicroInstruction, kind: type[T]) -> T:
    """Значение конкретного селектора, например AluB.FOUR."""
    for signal in signals:
        if isinstance(signal, kind):
            return signal
    raise ValueError(f"не задан {kind.__name__}")


def validate(signals: MicroInstruction) -> None:
    """Проверка соединений до начала такта."""
    selectors = [type(s) for s in signals if not isinstance(s, Signal)]
    if len(set(signals)) != len(signals) or len(set(selectors)) != len(selectors):
        raise ValueError("повторный сигнал или селектор")
    for a, b in (
        (Signal.DM_RD, Signal.DM_WR),
        (Signal.IO_RD, Signal.IO_WR),
        (Signal.IF_Z, Signal.IF_NZ),
        (Signal.HALT, Signal.TRAP),
    ):
        if a in signals and b in signals:
            raise ValueError(f"несовместимые сигналы {a.name} и {b.name}")
    mode = select(signals, MpcSel)
    if mode == MpcSel.JUMP:
        if not 0 <= select(signals, NextAddr).address < ROM_SIZE:
            raise ValueError("недопустимый адрес микроперехода")
    elif NextAddr in selectors or Signal.IF_Z in signals or Signal.IF_NZ in signals:
        raise ValueError("условие и адрес допустимы только для JUMP")
    if Signal.IR_WE in signals and Signal.PM_RD not in signals:
        raise ValueError("для записи IR требуется pm_rd")
    if Signal.RF_WE in signals:
        source = select(signals, Writeback)
        if source == Writeback.DMEM and Signal.DM_RD not in signals:
            raise ValueError("для записи из DMEM требуется dm_rd")
        if source == Writeback.INPUT and Signal.IO_RD not in signals:
            raise ValueError("для записи из INPUT требуется io_rd")

    needs_alu = Writeback.ALU in signals or any(
        s in signals for s in (Signal.PC_WE, Signal.DM_RD, Signal.DM_WR, Signal.C_WE, Signal.Z_WE)
    )
    for kind, needed in (
        (AluOp, needs_alu),
        (AluA, needs_alu),
        (AluB, needs_alu),
        (ReadA, AluA.RF1 in signals),
        (ReadB, AluB.RF2 in signals or Signal.DM_WR in signals or Signal.IO_WR in signals),
    ):
        if (kind in selectors) != needed:
            raise ValueError(f"лишний или пропущенный селектор {kind.__name__}")


def signal_name(signal: ControlSignal) -> str:
    if isinstance(signal, Signal):
        return signal.name.lower()
    if isinstance(signal, NextAddr):
        return f"next_addr={signal.address}"
    if isinstance(signal, Writeback):
        return f"wb_sel={signal.name}"
    if isinstance(signal, MpcSel):
        return f"mpc_sel={signal.name}"
    if isinstance(signal, ReadA):
        return f"read_a={signal.name}"
    if isinstance(signal, ReadB):
        return f"read_b={signal.name}"
    if isinstance(signal, AluA):
        return f"alu_a={signal.name}"
    if isinstance(signal, AluB):
        return f"alu_b={signal.name}"
    return f"alu_op={signal.name}"


# Начала микропрограмм идут подряд по порядку opcode. Первый адрес 0x10.
OPCODE_LUT = tuple(0x10 + code if code in Opcode else TRAP_ADDR for code in range(256))

# Каждый адрес хранит свой список. Незаполненные строки останавливают модель.
MICROPROGRAM: list[MicroInstruction] = [[Signal.TRAP, MpcSel.HOLD] for _ in range(ROM_SIZE)]

MICROPROGRAM[0x00] = [
    AluA.PC,
    AluB.FOUR,
    AluOp.ADD,
    Signal.PC_WE,
    Signal.PM_RD,
    Signal.IR_WE,
    MpcSel.NEXT,
]  # FETCH
MICROPROGRAM[0x01] = [MpcSel.DISPATCH]  # DISPATCH
MICROPROGRAM[0x02] = [Signal.IF_Z, MpcSel.JUMP, NextAddr(0x06)]  # BRANCH_IF_Z
MICROPROGRAM[0x03] = [MpcSel.FETCH]  # SKIP_IF_NZ
MICROPROGRAM[0x04] = [Signal.IF_NZ, MpcSel.JUMP, NextAddr(0x06)]  # BRANCH_IF_NZ
MICROPROGRAM[0x05] = [MpcSel.FETCH]  # SKIP_IF_Z
MICROPROGRAM[0x06] = [AluA.PC, AluB.SIMM16, AluOp.ADD, Signal.PC_WE, MpcSel.FETCH]  # BRANCH_TAKEN


# Общие входы ALU для двух регистров, адреса памяти и сравнения.
REGISTERS: MicroInstruction = [ReadA.REG2, ReadB.REG3, AluA.RF1, AluB.RF2]
BASE_OFFSET: MicroInstruction = [ReadA.REG2, AluA.RF1, AluB.SIMM16, AluOp.ADD]
COMPARE: MicroInstruction = [ReadA.REG1, ReadB.REG2, AluA.RF1, AluB.RF2]
WRITE_RESULT_Z: MicroInstruction = [Writeback.ALU, Signal.Z_WE, Signal.RF_WE, MpcSel.FETCH]
WRITE_RESULT_CZ: MicroInstruction = [
    Writeback.ALU,
    Signal.Z_WE,
    Signal.C_WE,
    Signal.RF_WE,
    MpcSel.FETCH,
]

MICROPROGRAM[0x10] = [MpcSel.FETCH]  # NOP
MICROPROGRAM[0x11] = [*REGISTERS, AluOp.ADD, *WRITE_RESULT_CZ]  # ADD
MICROPROGRAM[0x12] = [*REGISTERS, AluOp.ADC, *WRITE_RESULT_CZ]  # ADC
MICROPROGRAM[0x13] = [*REGISTERS, AluOp.SUB, *WRITE_RESULT_CZ]  # SUB
MICROPROGRAM[0x14] = [*REGISTERS, AluOp.SBC, *WRITE_RESULT_CZ]  # SBC
MICROPROGRAM[0x15] = [*BASE_OFFSET, *WRITE_RESULT_Z]  # ADDI
MICROPROGRAM[0x16] = [*REGISTERS, AluOp.MUL, *WRITE_RESULT_Z]  # MUL
MICROPROGRAM[0x17] = [*REGISTERS, AluOp.DIV, *WRITE_RESULT_Z]  # DIV
MICROPROGRAM[0x18] = [*REGISTERS, AluOp.DIVU, *WRITE_RESULT_Z]  # DIVU
MICROPROGRAM[0x19] = [*REGISTERS, AluOp.REM, *WRITE_RESULT_Z]  # REM
MICROPROGRAM[0x1A] = [*REGISTERS, AluOp.REMU, *WRITE_RESULT_Z]  # REMU
MICROPROGRAM[0x1B] = [*REGISTERS, AluOp.AND, *WRITE_RESULT_Z]  # AND
MICROPROGRAM[0x1C] = [*REGISTERS, AluOp.OR, *WRITE_RESULT_Z]  # OR
MICROPROGRAM[0x1D] = [*REGISTERS, AluOp.XOR, *WRITE_RESULT_Z]  # XOR
MICROPROGRAM[0x1E] = [ReadA.REG2, AluA.RF1, AluB.UIMM16, AluOp.OR, *WRITE_RESULT_Z]  # ORI
MICROPROGRAM[0x1F] = [
    ReadA.REG2,
    AluA.RF1,
    AluB.HI16,
    AluOp.ADD,
    Writeback.ALU,
    Signal.RF_WE,
    MpcSel.FETCH,
]  # LUI
MICROPROGRAM[0x20] = [*REGISTERS, AluOp.SHL, *WRITE_RESULT_Z]  # SHL
MICROPROGRAM[0x21] = [*REGISTERS, AluOp.SHR, *WRITE_RESULT_Z]  # SHR
MICROPROGRAM[0x22] = [*REGISTERS, AluOp.SAR, *WRITE_RESULT_Z]  # SAR
MICROPROGRAM[0x23] = [*REGISTERS, AluOp.SLT, *WRITE_RESULT_Z]  # SLT
MICROPROGRAM[0x24] = [*REGISTERS, AluOp.SLTU, *WRITE_RESULT_Z]  # SLTU

MICROPROGRAM[0x25] = [*BASE_OFFSET, Writeback.DMEM, Signal.RF_WE, Signal.DM_RD, MpcSel.FETCH]  # LDW
MICROPROGRAM[0x26] = [
    ReadA.REG2,
    ReadB.REG1,
    AluA.RF1,
    AluB.SIMM16,
    AluOp.ADD,
    Signal.DM_WR,
    MpcSel.FETCH,
]  # STW
MICROPROGRAM[0x27] = [
    *BASE_OFFSET,
    Writeback.DMEM,
    Signal.RF_WE,
    Signal.DM_RD,
    Signal.BYTE,
    MpcSel.FETCH,
]  # LDB
MICROPROGRAM[0x28] = [
    ReadA.REG2,
    ReadB.REG1,
    AluA.RF1,
    AluB.SIMM16,
    AluOp.ADD,
    Signal.DM_WR,
    Signal.BYTE,
    MpcSel.FETCH,
]  # STB

MICROPROGRAM[0x29] = [*COMPARE, AluOp.SUB, Signal.Z_WE, MpcSel.JUMP, NextAddr(0x02)]  # BEQ
MICROPROGRAM[0x2A] = [*COMPARE, AluOp.SUB, Signal.Z_WE, MpcSel.JUMP, NextAddr(0x04)]  # BNE
MICROPROGRAM[0x2B] = [*COMPARE, AluOp.SLT, Signal.Z_WE, MpcSel.JUMP, NextAddr(0x04)]  # BLT
MICROPROGRAM[0x2C] = [*COMPARE, AluOp.SLTU, Signal.Z_WE, MpcSel.JUMP, NextAddr(0x04)]  # BLTU
MICROPROGRAM[0x2D] = [*COMPARE, AluOp.SLT, Signal.Z_WE, MpcSel.JUMP, NextAddr(0x02)]  # BGE
MICROPROGRAM[0x2E] = [*COMPARE, AluOp.SLTU, Signal.Z_WE, MpcSel.JUMP, NextAddr(0x02)]  # BGEU

MICROPROGRAM[0x2F] = [
    AluA.PC,
    AluB.SIMM16,
    AluOp.ADD,
    Writeback.PC,
    Signal.RF_WE,
    Signal.PC_WE,
    MpcSel.FETCH,
]  # JAL
MICROPROGRAM[0x30] = [*BASE_OFFSET, Writeback.PC, Signal.RF_WE, Signal.PC_WE, MpcSel.FETCH]  # JALR
MICROPROGRAM[0x31] = [Writeback.INPUT, Signal.RF_WE, Signal.IO_RD, MpcSel.FETCH]  # IN
MICROPROGRAM[0x32] = [ReadB.REG1, Signal.IO_WR, MpcSel.FETCH]  # OUT
MICROPROGRAM[0x33] = [Signal.HALT, MpcSel.HOLD]  # HALT
