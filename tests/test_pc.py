import pytest

from datapath import StopReason
from image import ProgramImage
from isa import Instruction, Opcode, encode
from machine import Machine
from tools.golden import check_equal


@pytest.mark.parametrize(
    ("instruction", "stop_reason", "ticks", "retired", "fault_detail"),
    [
        (Instruction(Opcode.HALT), StopReason.HALT, 3, 1, None),
        (Instruction(Opcode.NOP), StopReason.MODEL_ERROR, 4, 1, "обращение за границы памяти"),
        (
            Instruction(Opcode.JAL, reg1=1),
            StopReason.MODEL_ERROR,
            3,
            0,
            "недопустимый адрес перехода",
        ),
    ],
)
def test_fetch_at_end_of_pmem(
    instruction: Instruction,
    stop_reason: StopReason,
    ticks: int,
    retired: int,
    fault_detail: str | None,
) -> None:
    word = encode(instruction)
    text = word.to_bytes(4, "little")
    cpu = Machine(ProgramImage(0, text), pmem_size=len(text))

    cpu.step_tick()
    check_equal((cpu.datapath.state.pc, cpu.datapath.state.ir), (4, word))

    result = cpu.run()
    check_equal(
        (result.stop_reason, result.ticks, result.instructions), (stop_reason, ticks, retired)
    )
    check_equal(result.fault_detail, fault_detail)
    check_equal((cpu.datapath.state.pc, cpu.datapath.state.ir), (4, word))
    check_equal(cpu.datapath.registers.read(1), 0)
