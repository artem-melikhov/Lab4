import argparse
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

from isa import MASK32, dump_code

# Формат заголовка - little-endian, 7 чисел по 4 байта
HEADER = struct.Struct("<7I")


@dataclass(frozen=True)
class ProgramImage:
    entry: int
    text: bytes
    data: bytes = b""
    text_base: int = 0
    data_base: int = 0
    bss_base: int = 0
    bss_size: int = 0

    def __post_init__(self) -> None:
        values = (
            self.entry,
            self.text_base,
            len(self.text),
            self.data_base,
            len(self.data),
            self.bss_base,
            self.bss_size,
        )

        if any(not 0 <= value <= MASK32 for value in values):
            raise ValueError("поле образа выходит за диапазон uint32")
        if not self.text or self.text_base % 4 or len(self.text) % 4:
            raise ValueError("секция text должна содержать выровненные четырёхбайтовые инструкции")
        if self.entry % 4 or not self.text_base <= self.entry < self.text_base + len(self.text):
            raise ValueError("entry должен указывать на выровненную инструкцию внутри секции text")
        for base, size in (
            (self.text_base, len(self.text)),
            (self.data_base, len(self.data)),
            (self.bss_base, self.bss_size),
        ):
            if base + size > (1 << 32):
                raise ValueError("переполнение адреса секции")
        if self.bss_base % 4:
            raise ValueError("начальный адрес BSS должен быть кратен 4")
        if self.bss_size and self.bss_base < self.data_base + len(self.data):
            raise ValueError("BSS должна располагаться после data без перекрытия")

    def to_bytes(self) -> bytes:
        header = HEADER.pack(
            self.entry,
            self.text_base,
            len(self.text),
            self.data_base,
            len(self.data),
            self.bss_base,
            self.bss_size,
        )
        return header + self.text + self.data

    @classmethod
    def from_bytes(cls, content: bytes) -> "ProgramImage":
        if len(content) < HEADER.size:
            raise ValueError("неполный заголовок образа")
        (
            entry,
            text_base,
            text_size,
            data_base,
            data_size,
            bss_base,
            bss_size,
        ) = HEADER.unpack_from(content)
        if len(content) != HEADER.size + text_size + data_size:
            raise ValueError("размер содержимого образа отличается от указанного в заголовке")

        end = HEADER.size + text_size

        return cls(
            entry,
            content[HEADER.size : end],
            content[end:],
            text_base,
            data_base,
            bss_base,
            bss_size,
        )


def dump_image(image: ProgramImage) -> str:
    result = f"AC4 image, entry={image.entry:08X}\n\nPMEM\n"
    result += dump_code(image.text, image.text_base)
    result += "\nDMEM (.data)\n"
    for offset in range(0, len(image.data), 16):
        chunk = image.data[offset : offset + 16]
        result += f"{image.data_base + offset:08X} - {chunk.hex(' ').upper()}\n"
    result += f"\nBSS {image.bss_base:08X} + {image.bss_size} bytes (zero-filled)\n"
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    parser.add_argument("--dump", required=True, type=Path)
    args = parser.parse_args()
    image = ProgramImage.from_bytes(args.image.read_bytes())
    args.dump.write_text(dump_image(image), encoding="utf-8", newline="\n")
    sys.stderr.write(
        f"image inspected: {len(image.text)} code bytes, {len(image.data)} data bytes\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
