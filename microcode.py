from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict


class ControlField(TypedDict):
    lsb: int
    width: int
    values: NotRequired[dict[str, int]]


WORD_BITS = 64
ROM_SIZE = 256
TRAP_ADDR = 0x0B
USED_BITS = 49
FIELDS: dict[str, ControlField] = {
    "next_addr": {"lsb": 0, "width": 8},
    "next_mode": {
        "lsb": 8,
        "width": 3,
        "values": {"SEQ": 0, "JUMP": 1, "DISPATCH": 2, "FETCH": 3, "COND": 4, "HOLD": 5},
    },
    "cond": {
        "lsb": 11,
        "width": 3,
        "values": {"EQ": 0, "NE": 1, "LT": 2, "LTU": 3, "GE": 4, "GEU": 5},
    },
    "alu_op": {
        "lsb": 14,
        "width": 5,
        "values": {
            "ADD": 0,
            "ADC": 1,
            "SUB": 2,
            "SBC": 3,
            "MUL": 4,
            "DIV": 5,
            "DIVU": 6,
            "REM": 7,
            "REMU": 8,
            "AND": 9,
            "OR": 10,
            "XOR": 11,
            "SHL": 12,
            "SHR": 13,
            "SAR": 14,
            "SLT": 15,
            "SLTU": 16,
            "PASS_B": 17,
        },
    },
    "alu_a": {"lsb": 19, "width": 2, "values": {"A": 0, "PC": 1, "ZERO": 2}},
    "alu_b": {
        "lsb": 21,
        "width": 3,
        "values": {"B": 0, "SIMM16": 1, "UIMM16": 2, "FOUR": 3, "HI16": 4, "ZERO": 5},
    },
    "read_a": {"lsb": 24, "width": 2, "values": {"reg1": 0, "reg2": 1, "reg3": 2, "ZERO": 3}},
    "read_b": {"lsb": 26, "width": 2, "values": {"reg1": 0, "reg2": 1, "reg3": 2, "ZERO": 3}},
    "ab_we": {"lsb": 28, "width": 1},
    "r_we": {"lsb": 29, "width": 1},
    "flags_we": {"lsb": 30, "width": 2, "values": {"KEEP": 0, "Z": 1, "CZ": 3}},
    "rf_we": {"lsb": 32, "width": 1},
    "wb_sel": {"lsb": 33, "width": 2, "values": {"R": 0, "DMDR": 1, "PC": 2, "IODR": 3}},
    "pc_we": {"lsb": 35, "width": 1},
    "pc_sel": {"lsb": 36, "width": 1, "values": {"ALU": 0, "R": 1}},
    "paddr_we": {"lsb": 37, "width": 1},
    "pm_rd": {"lsb": 38, "width": 1},
    "ir_we": {"lsb": 39, "width": 1},
    "daddr_we": {"lsb": 40, "width": 1},
    "dm_rd": {"lsb": 41, "width": 1},
    "dm_wr": {"lsb": 42, "width": 1},
    "byte": {"lsb": 43, "width": 1},
    "io_rd": {"lsb": 44, "width": 1},
    "io_wr": {"lsb": 45, "width": 1},
    "retire": {"lsb": 46, "width": 1},
    "stop": {"lsb": 47, "width": 2, "values": {"RUN": 0, "HALT": 1, "TRAP": 2}},
}


@dataclass(frozen=True)
class ControlStore:
    rom: bytes
    lut: bytes

    def __post_init__(self) -> None:
        if len(self.rom) != ROM_SIZE * (WORD_BITS // 8) or len(self.lut) != 256:
            raise ValueError("недопустимый размер ROM/LUT")

    @classmethod
    def load(cls, directory: Path) -> "ControlStore":
        return cls(
            (directory / "microcode-rom.bin").read_bytes(),
            (directory / "opcode-lut.bin").read_bytes(),
        )

    def read(self, address: int) -> int:
        if not 0 <= address < ROM_SIZE:
            raise ValueError("недопустимый микроадрес")
        offset = address * 8
        word = self.rom[offset : offset + 8]
        return int.from_bytes(word, "little")

    def decode(self, word: int) -> dict[str, int]:
        if not 0 <= word < (1 << USED_BITS):
            raise ValueError("ненулевые резервные биты микрокоманды")
        signals = {}
        for name, field in FIELDS.items():
            mask = (1 << field["width"]) - 1
            value = (word >> field["lsb"]) & mask
            if "values" in field and value not in field["values"].values():
                raise ValueError(f"резервное значение селектора управления: {name}")
            signals[name] = value
        return signals


def default_store() -> ControlStore:
    return ControlStore.load(Path(__file__).resolve().parent / "docs")
