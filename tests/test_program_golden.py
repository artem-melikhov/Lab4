from dataclasses import asdict
from io import StringIO
from pathlib import Path
from typing import NotRequired, TypedDict, cast

import pytest

from image import ProgramImage, dump_image
from linker import link
from machine import Machine
from tools.format_asm import format_source
from tools.golden import Header, Memories, check_equal, load_golden, memory_bytes, trace_excerpt
from translator import ObjectFile, assemble


class Configuration(TypedDict):
    pmem_size: int
    dmem_size: int
    max_ticks: int


class Word(TypedDict):
    address: int
    value: int


class Run(TypedDict):
    name: str
    input_hex: str
    output_hex: str
    remaining_hex: str
    stop_reason: str
    ticks: int
    instructions: int
    registers: list[int]
    latches: dict[str, int]
    mpc: int
    memories: Memories
    trace_ranges: list[list[int]]
    trace: str
    words: NotRequired[dict[str, Word]]


class Golden(Header):
    config: Configuration
    image_hex: str
    dump: str
    initial: Memories
    runs: list[Run]


CASES = sorted((Path(__file__).parent / "golden").glob("program_*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_assembled_program_golden(path: Path, tmp_path: Path) -> None:
    case = cast(Golden, load_golden(path))
    check_equal(case["mode"], "assembled_program")
    objects = []
    for name, source in case["sources"].items():
        check_equal(format_source(source), source)
        source_path = tmp_path / name
        source_path.write_text(source)
        object_path = source_path.with_suffix(".obj")
        object_path.write_text(assemble(source_path.read_text(), name).to_json())
        objects.append(ObjectFile.from_json(object_path.read_text()))
    config = case["config"]
    result = link(objects, pmem_size=config["pmem_size"], dmem_size=config["dmem_size"])
    binary = tmp_path / "program.bin"
    binary.write_bytes(result.image.to_bytes())
    check_equal(binary.read_bytes(), bytes.fromhex(case["image_hex"]))
    image = ProgramImage.from_bytes(binary.read_bytes())
    check_equal(dump_image(image), case["dump"])
    for expected in case["runs"]:
        cpu = Machine(
            image,
            bytes.fromhex(expected["input_hex"]),
            pmem_size=config["pmem_size"],
            dmem_size=config["dmem_size"],
            source_map=result.source_map,
        )
        check_equal(cpu.datapath.pmem.snapshot(), memory_bytes(case["initial"]["pmem"]))
        check_equal(cpu.datapath.dmem.snapshot(), memory_bytes(case["initial"]["dmem"]))
        trace = StringIO()
        run = cpu.run(config["max_ticks"], trace=trace)
        check_equal(run.output, bytes.fromhex(expected["output_hex"]))
        check_equal(cpu.datapath.ports.remaining, bytes.fromhex(expected["remaining_hex"]))
        check_equal(run.stop_reason, expected["stop_reason"])
        check_equal(
            run.fault_detail,
            "входной поток исчерпан" if run.stop_reason == "input_exhausted" else None,
        )
        check_equal((run.ticks, run.instructions), (expected["ticks"], expected["instructions"]))
        check_equal(list(cpu.datapath.registers.snapshot()), expected["registers"])
        check_equal(asdict(cpu.datapath.state), expected["latches"])
        check_equal(cpu.mpc, expected["mpc"])
        check_equal(cpu.datapath.pmem.snapshot(), memory_bytes(expected["memories"]["pmem"]))
        check_equal(cpu.datapath.dmem.snapshot(), memory_bytes(expected["memories"]["dmem"]))
        memory = cpu.datapath.dmem.snapshot()
        for word in expected.get("words", {}).values():
            address = word["address"]
            check_equal(address % 4, 0)
            if not (0 <= address <= len(memory) - 4):
                raise AssertionError("Проверяемое слово выходит за границы памяти")
            check_equal(int.from_bytes(memory[address : address + 4], "little"), word["value"])
        check_equal(
            trace_excerpt(trace.getvalue(), expected["trace_ranges"], run.ticks), expected["trace"]
        )
