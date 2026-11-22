import json
from dataclasses import asdict
from io import StringIO
from pathlib import Path
from typing import TypedDict, cast

import pytest

from image import ProgramImage, dump_image
from linker import link
from machine import Machine, read_source_map
from tools.format_asm import format_source
from tools.golden import Header, Memories, check_equal, load_golden, memory_bytes
from translator import ObjectFile, assemble


class Configuration(TypedDict):
    text_base: int
    data_base: int
    pmem_size: int
    dmem_size: int
    max_ticks: int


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


class Variant(TypedDict):
    name: str
    order: list[str]
    config: Configuration
    image_hex: str
    dump: str
    link_map: str
    source_map: dict[str, str]
    initial: Memories
    expected: Expected


class Golden(Header):
    objects: dict[str, dict[str, object]]
    input_hex: str
    runs: list[Variant]


CASES = sorted((Path(__file__).parent / "golden").glob("link_*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_separate_assembly_link_and_relocation_golden(path: Path, tmp_path: Path) -> None:
    case = cast(Golden, load_golden(path))
    check_equal(case["mode"], "linked_program")
    if len(case["sources"]) < 2:
        raise AssertionError("Для проверки компоновки нужны минимум два исходника")
    saved = {}
    for name, source in case["sources"].items():
        check_equal(format_source(source), source)
        source_path = tmp_path / name
        source_path.write_text(source)
        obj = assemble(source_path.read_text(), name)
        check_equal(obj.to_dict(), case["objects"][name])
        object_path = source_path.with_suffix(".obj")
        object_path.write_text(obj.to_json())
        saved[name] = object_path.read_bytes()
        source_path.unlink()

    images = []
    outcomes = []
    for variant in case["runs"]:
        # Читаем готовые объекты: изменение размещения не требует повторной трансляции
        units = [
            ObjectFile.from_json((tmp_path / name).with_suffix(".obj").read_text())
            for name in variant["order"]
        ]
        config = variant["config"]
        linked = link(
            units,
            text_base=config["text_base"],
            data_base=config["data_base"],
            pmem_size=config["pmem_size"],
            dmem_size=config["dmem_size"],
        )
        check_equal(linked.map_text, variant["link_map"])
        check_equal(json.loads(linked.debug_json()), variant["source_map"])
        directory = tmp_path / variant["name"]
        directory.mkdir()
        binary = directory / "program.bin"
        binary.write_bytes(linked.image.to_bytes())
        check_equal(binary.read_bytes(), bytes.fromhex(variant["image_hex"]))
        images.append(binary.read_bytes())
        image = ProgramImage.from_bytes(binary.read_bytes())
        check_equal(dump_image(image), variant["dump"])
        debug = directory / "program.debug.json"
        debug.write_text(linked.debug_json())
        cpu = Machine(
            image,
            bytes.fromhex(case["input_hex"]),
            pmem_size=config["pmem_size"],
            dmem_size=config["dmem_size"],
            source_map=read_source_map(debug),
        )
        check_equal(cpu.datapath.pmem.snapshot(), memory_bytes(variant["initial"]["pmem"]))
        check_equal(cpu.datapath.dmem.snapshot(), memory_bytes(variant["initial"]["dmem"]))
        trace = StringIO()
        run = cpu.run(config["max_ticks"], trace=trace)
        expected = variant["expected"]
        check_equal(run.output, bytes.fromhex(expected["output_hex"]))
        check_equal(cpu.datapath.ports.remaining, bytes.fromhex(expected["remaining_hex"]))
        check_equal(
            (run.stop_reason, run.fault_detail), (expected["stop_reason"], expected["fault_detail"])
        )
        check_equal((run.ticks, run.instructions), (expected["ticks"], expected["instructions"]))
        check_equal(cpu.mpc, expected["mpc"])
        check_equal(list(cpu.datapath.registers.snapshot()), expected["registers"])
        check_equal(asdict(cpu.datapath.state), expected["latches"])
        check_equal(cpu.datapath.pmem.snapshot(), memory_bytes(expected["memories"]["pmem"]))
        check_equal(cpu.datapath.dmem.snapshot(), memory_bytes(expected["memories"]["dmem"]))
        check_equal(trace.getvalue(), expected["trace"])
        outcomes.append((run.output, run.stop_reason, run.ticks, run.instructions))
        for name, payload in saved.items():
            check_equal((tmp_path / name).with_suffix(".obj").read_bytes(), payload)
    if len(images) < 2:
        raise AssertionError("Нужны минимум два варианта размещения программы")
    if images[0] == images[1]:
        raise AssertionError("Разные размещения должны давать разные образы")
    for outcome in outcomes:
        check_equal(outcome, outcomes[0])
