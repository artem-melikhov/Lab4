from dataclasses import dataclass
from enum import IntEnum

MASK32 = 0xFFFFFFFF


class Opcode(IntEnum):
    NOP = 0x00
    ADD = 0x01
    ADC = 0x02
    SUB = 0x03
    SBC = 0x04
    ADDI = 0x05
    MUL = 0x06
    DIV = 0x07
    DIVU = 0x08
    REM = 0x09
    REMU = 0x0A
    AND = 0x0B
    OR = 0x0C
    XOR = 0x0D
    ORI = 0x0E
    LUI = 0x0F
    SHL = 0x10
    SHR = 0x11
    SAR = 0x12
    SLT = 0x13
    SLTU = 0x14
    LDW = 0x15
    STW = 0x16
    LDB = 0x17
    STB = 0x18
    BEQ = 0x19
    BNE = 0x1A
    BLT = 0x1B
    BLTU = 0x1C
    BGE = 0x1D
    BGEU = 0x1E
    JAL = 0x1F
    JALR = 0x20
    IN = 0x21
    OUT = 0x22
    HALT = 0x23


MEMORY_OPS = {Opcode.LDW, Opcode.STW, Opcode.LDB, Opcode.STB}
BRANCH_OPS = {Opcode.BEQ, Opcode.BNE, Opcode.BLT, Opcode.BLTU, Opcode.BGE, Opcode.BGEU}
IMMEDIATE_OPS = MEMORY_OPS | {Opcode.ADDI, Opcode.ORI, Opcode.JALR}


def u32(value: int) -> int:
    return value & MASK32


def signed(value: int, bits: int = 32) -> int:
    value &= (1 << bits) - 1
    if value & (1 << (bits - 1)):
        return value - (1 << bits)
    return value


def instruction_format(opcode: Opcode) -> str:
    if opcode in {Opcode.NOP, Opcode.HALT}:
        return "no_operands"
    if opcode in IMMEDIATE_OPS:
        return "immediate"
    if opcode in BRANCH_OPS:
        return "branch"
    if opcode == Opcode.LUI:
        return "upper_immediate"
    if opcode == Opcode.JAL:
        return "jump"
    if opcode in {Opcode.IN, Opcode.OUT}:
        return "port"
    return "register"


@dataclass(frozen=True)
class Instruction:
    opcode: Opcode
    reg1: int = 0
    reg2: int = 0
    reg3: int = 0
    imm: int = 0


def encode(instruction: Instruction) -> int:
    try:
        op = Opcode(instruction.opcode)
    except ValueError as error:
        raise ValueError(f"недопустимый Opcode: {instruction.opcode}") from error
    format_name = instruction_format(op)
    reg1, reg2, reg3, imm = instruction.reg1, instruction.reg2, instruction.reg3, instruction.imm
    if any(not 0 <= reg < 16 for reg in (reg1, reg2, reg3)):
        raise ValueError("номер регистра вне диапазона")
    if (format_name != "register" and reg3 != 0) or (
        format_name in {"no_operands", "jump", "port", "upper_immediate"} and reg2 != 0
    ):
        raise ValueError("неиспользуемое поле регистра должно быть нулевым")
    if format_name == "no_operands" and (reg1 or imm):
        raise ValueError(f"инструкция {op.name} не принимает операнды")
    if format_name == "register" and imm:
        raise ValueError("регистровый формат не содержит immediate")
    word = (int(op) << 24) | (reg1 << 20)
    if format_name == "register":
        return word | (reg2 << 16) | (reg3 << 12)
    unsigned_imm = format_name in {"port", "upper_immediate", "no_operands"} or op == Opcode.ORI
    if unsigned_imm:
        low, high = 0, 0xFFFF
    else:
        low, high = -32768, 32767
    if not low <= imm <= high:
        raise ValueError("immediate вне диапазона")
    if format_name in {"branch", "jump"} and imm % 4:
        raise ValueError("смещение должно быть кратно 4 байтам")
    return word | (reg2 << 16) | (imm & 0xFFFF)


def decode(word: int) -> Instruction:
    if not 0 <= word <= MASK32:
        raise ValueError("машинное слово вне диапазона")
    try:
        op = Opcode(word >> 24)
    except ValueError as error:
        raise ValueError(f"недопустимый Opcode: {word >> 24}") from error
    format_name = instruction_format(op)
    reg1, reg2, reg3 = (word >> 20) & 15, (word >> 16) & 15, (word >> 12) & 15
    if format_name == "no_operands":
        if word & 0xFFFFFF:
            raise ValueError(f"ненулевые резервные биты {op.name}")
        return Instruction(op)
    if format_name == "register":
        if word & 0xFFF:
            raise ValueError("ненулевые резервные биты регистрового формата")
        return Instruction(op, reg1=reg1, reg2=reg2, reg3=reg3)
    if format_name in {"port", "upper_immediate", "jump"} and reg2:
        raise ValueError("ненулевое резервное поле регистра")
    immediate = word & 0xFFFF
    if format_name not in {"port", "upper_immediate"} and op != Opcode.ORI:
        immediate = signed(immediate, 16)
    if format_name not in {"immediate", "branch"}:
        reg2 = 0
    return Instruction(op, reg1=reg1, reg2=reg2, imm=immediate)


def register_name(index: int) -> str:
    if index == 14:
        return "sp"
    if index == 15:
        return "ra"
    return f"r{index}"


def disassemble(instruction: Instruction, pc: int) -> str:
    op = instruction.opcode
    format_name = instruction_format(op)
    reg1 = register_name(instruction.reg1)
    reg2 = register_name(instruction.reg2)
    reg3 = register_name(instruction.reg3)
    imm = instruction.imm
    name = op.name.lower()
    if format_name == "no_operands":
        return name
    if format_name == "register":
        operands = f"{reg1}, {reg2}, {reg3}"
    elif op in MEMORY_OPS:
        offset = ""
        if imm > 0:
            offset = f" + {imm}"
        elif imm < 0:
            offset = f" - {-imm}"
        operands = f"{reg1}, [{reg2}{offset}]"
    elif format_name == "branch":
        operands = f"{reg1}, {reg2}, 0x{u32(pc + 4 + imm):08X}"
    elif format_name == "jump":
        operands = f"{reg1}, 0x{u32(pc + 4 + imm):08X}"
    elif format_name == "upper_immediate":
        operands = f"{reg1}, 0x{imm:04X}"
    elif format_name == "port":
        operands = f"{reg1}, {imm}"
    else:
        literal = f"0x{imm:04X}" if op == Opcode.ORI else str(imm)
        operands = f"{reg1}, {reg2}, {literal}"
    return f"{name} {operands}"


def dump_code(code: bytes, base: int = 0) -> str:
    if base < 0 or base % 4 or len(code) % 4 or base + len(code) > (1 << 32):
        raise ValueError("недопустимый диапазон кода или выравнивание")
    lines = []
    for offset in range(0, len(code), 4):
        word = int.from_bytes(code[offset : offset + 4], "little")
        pc = base + offset
        try:
            mnemonic = disassemble(decode(word), pc)
        except ValueError:
            mnemonic = f".word 0x{word:08X} ; недопустимая инструкция"
        lines.append(f"{pc:08X} - {word:08X} - {mnemonic}")
    return "\n".join(lines) + ("\n" if lines else "")
