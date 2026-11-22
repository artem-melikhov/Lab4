from dataclasses import asdict
from io import StringIO
from pathlib import Path
from typing import TypedDict, cast

import pytest

from image import ProgramImage, dump_image
from machine import Machine
from tools.format_asm import format_source
from tools.golden import Header, Memories, check_equal, load_golden, memory_bytes


class Configuration(TypedDict):
    pmem_size: int
    dmem_size: int
    max_ticks: int
    source_map: dict[str, str]


class Expected(TypedDict):
    output_hex: str
    remaining_hex: str
    stop_reason: str
    fault_detail: str | None
    ticks: int
    instructions: int
    mpc: int
    registers: list[int]
    latches: dict[str, int]
    memories: Memories
    trace: str


class Golden(Header):
    image_hex: str
    dump: str
    input_hex: str
    config: Configuration
    initial: Memories
    expected: Expected


CASES = sorted((Path(__file__).parent / "golden").glob("cpu_*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_manual_image_golden(path: Path, tmp_path: Path) -> None:
    case = cast(Golden, load_golden(path))
    check_equal(case["mode"], "manual_image")
    for name, source in case["sources"].items():
        check_equal(format_source(source), source)
        (tmp_path / name).write_text(source)
    image_path = tmp_path / "program.bin"
    image_path.write_bytes(bytes.fromhex(case["image_hex"]))
    image = ProgramImage.from_bytes(image_path.read_bytes())
    check_equal(dump_image(image), case["dump"])
    config = case["config"]
    cpu = Machine(
        image,
        bytes.fromhex(case["input_hex"]),
        pmem_size=config["pmem_size"],
        dmem_size=config["dmem_size"],
        source_map={int(key, 0): value for key, value in config["source_map"].items()},
    )
    check_equal(cpu.datapath.pmem.snapshot(), memory_bytes(case["initial"]["pmem"]))
    check_equal(cpu.datapath.dmem.snapshot(), memory_bytes(case["initial"]["dmem"]))
    trace = StringIO()
    result = cpu.run(config["max_ticks"], trace=trace)
    expected = case["expected"]
    check_equal(result.output, bytes.fromhex(expected["output_hex"]))
    check_equal(cpu.datapath.ports.remaining, bytes.fromhex(expected["remaining_hex"]))
    check_equal(result.stop_reason, expected["stop_reason"])
    check_equal(result.fault_detail, expected["fault_detail"])
    check_equal((result.ticks, result.instructions), (expected["ticks"], expected["instructions"]))
    check_equal(cpu.mpc, expected["mpc"])
    check_equal(list(cpu.datapath.registers.snapshot()), expected["registers"])
    check_equal(asdict(cpu.datapath.state), expected["latches"])
    check_equal(cpu.datapath.pmem.snapshot(), memory_bytes(expected["memories"]["pmem"]))
    check_equal(cpu.datapath.dmem.snapshot(), memory_bytes(expected["memories"]["dmem"]))
    check_equal(trace.getvalue(), expected["trace"])
