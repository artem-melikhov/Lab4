import pytest

from datapath import MachineFault, StopReason
from image import ProgramImage
from isa import BRANCH_OPS, Instruction, Opcode, encode, instruction_format
from machine import Machine
from microcode import (
    MICROPROGRAM,
    OPCODE_LUT,
    ROM_SIZE,
    TRAP_ADDR,
    AluA,
    AluB,
    AluOp,
    MicroInstruction,
    MpcSel,
    NextAddr,
    ReadA,
    ReadB,
    Signal,
    Writeback,
    validate,
)
from tools.golden import check_equal


def machine_for(instruction: Instruction) -> Machine:
    return Machine(ProgramImage(0, encode(instruction).to_bytes(4, "little")), b"X")


@pytest.mark.parametrize("opcode", list(Opcode), ids=lambda op: op.name)
def test_instruction_timing(opcode: Opcode) -> None:
    if instruction_format(opcode) == "register":
        instruction = Instruction(opcode, reg1=1, reg2=2, reg3=3)
    else:
        instruction = Instruction(opcode, imm=int(opcode == Opcode.OUT))
    cpu = machine_for(instruction)
    cpu.datapath.registers.write(3, 1)
    ticks = 5 if opcode in BRANCH_OPS else 3
    cpu.run(max_ticks=2)
    check_equal(cpu.mpc, 0x10 + opcode)
    cpu.run(max_ticks=ticks - 1)
    check_equal(cpu.instructions, 0)
    cpu.step_tick()
    check_equal((cpu.ticks, cpu.instructions), (ticks, 1))
    if opcode == Opcode.HALT:
        check_equal(cpu.stop_reason, StopReason.HALT)
    else:
        check_equal((cpu.mpc, cpu.stop_reason), (0, None))


@pytest.mark.parametrize(
    ("opcode", "left", "right", "taken"),
    [
        (Opcode.BEQ, 1, 1, True),
        (Opcode.BEQ, 1, 2, False),
        (Opcode.BNE, 1, 1, False),
        (Opcode.BNE, 1, 2, True),
        (Opcode.BLT, 0xFFFFFFFF, 1, True),
        (Opcode.BLT, 1, 0xFFFFFFFF, False),
        (Opcode.BLTU, 0xFFFFFFFF, 1, False),
        (Opcode.BLTU, 1, 0xFFFFFFFF, True),
        (Opcode.BGE, 0xFFFFFFFF, 1, False),
        (Opcode.BGE, 1, 0xFFFFFFFF, True),
        (Opcode.BGEU, 0xFFFFFFFF, 1, True),
        (Opcode.BGEU, 1, 0xFFFFFFFF, False),
    ],
)
def test_branch_uses_saved_z(opcode: Opcode, left: int, right: int, taken: bool) -> None:
    cpu = machine_for(Instruction(opcode, reg1=1, reg2=2, imm=8))
    cpu.datapath.registers.write(1, left)
    cpu.datapath.registers.write(2, right)
    cpu.run(max_ticks=3)
    condition_addr = 0x02 if opcode in {Opcode.BEQ, Opcode.BGE, Opcode.BGEU} else 0x04
    check_equal(cpu.mpc, condition_addr)
    # Меняем операнды после сравнения. Переход уже зависит только от Z.
    cpu.datapath.registers.write(1, 0)
    cpu.datapath.registers.write(2, 0)
    record = cpu.step_tick()
    if record is None:
        pytest.fail("нет такта условного микроперехода")
    check_equal(record.condition, taken)
    check_equal(cpu.mpc, 0x06 if taken else condition_addr + 1)
    cpu.step_tick()
    check_equal((cpu.datapath.state.pc, cpu.mpc, cpu.instructions), (12 if taken else 4, 0, 1))


@pytest.mark.parametrize("opcode", [Opcode.LDW, Opcode.JALR])
def test_read_base_before_writeback(opcode: Opcode) -> None:
    cpu = machine_for(Instruction(opcode, reg1=1, reg2=1, imm=-4))
    cpu.datapath.registers.write(1, 12)
    cpu.datapath.dmem.write(8, 123)
    cpu.run(max_ticks=2)
    check_equal(cpu.datapath.registers.read(1), 12)
    cpu.step_tick()
    expected = (4, 123) if opcode == Opcode.LDW else (8, 4)
    check_equal((cpu.datapath.state.pc, cpu.datapath.registers.read(1)), expected)


@pytest.mark.parametrize("source", [Writeback.DMEM, Writeback.INPUT])
def test_writeback_requires_active_read(source: Writeback) -> None:
    with pytest.raises(ValueError, match="требуется"):
        validate([MpcSel.FETCH, Signal.RF_WE, source])


def test_microprogram_and_dispatch() -> None:
    check_equal(len(MICROPROGRAM), ROM_SIZE)
    check_equal(len(OPCODE_LUT), 256)
    used = set(range(7)) | {0x10 + opcode for opcode in Opcode}
    for addr, signals in enumerate(MICROPROGRAM):
        validate(signals)
        if addr not in used:
            check_equal(signals, [Signal.TRAP, MpcSel.HOLD])
        if addr not in set(Opcode):
            check_equal(OPCODE_LUT[addr], TRAP_ADDR)
    check_equal(
        MICROPROGRAM[0],
        [AluA.PC, AluB.FOUR, AluOp.ADD, Signal.PC_WE, Signal.PM_RD, Signal.IR_WE, MpcSel.NEXT],
    )
    check_equal(MICROPROGRAM[1], [MpcSel.DISPATCH])


def test_lui_reads_zero_register_and_returns_to_fetch() -> None:
    cpu = machine_for(Instruction(Opcode.LUI, reg1=1, imm=0xABCD))
    cpu.datapath.registers.write(1, 123)
    cpu.run(max_ticks=2)
    check_equal(
        cpu.microprogram[cpu.mpc],
        [ReadA.REG2, AluA.RF1, AluB.HI16, AluOp.ADD, Writeback.ALU, Signal.RF_WE, MpcSel.FETCH],
    )
    cpu.step_tick()
    check_equal((cpu.datapath.registers.read(1), cpu.mpc), (0xABCD0000, 0))


@pytest.mark.parametrize(
    "signals",
    [
        [],
        [MpcSel.NEXT, MpcSel.JUMP],
        [Signal.IO_RD, Signal.IO_RD, MpcSel.FETCH],
        [Signal.DM_RD, Signal.DM_WR, MpcSel.FETCH],
        [Signal.IR_WE, MpcSel.FETCH],
        [Signal.RF_WE, MpcSel.FETCH],
        [MpcSel.JUMP],
        [MpcSel.JUMP, NextAddr(256)],
        [MpcSel.JUMP, Signal.IF_Z, Signal.IF_NZ, NextAddr(6)],
        [MpcSel.FETCH, ReadA.REG1],
        [AluA.PC, AluA.RF1, *MICROPROGRAM[0]],
        [Signal.PC_WE, MpcSel.FETCH],
    ],
)
def test_invalid_signals_cannot_commit(signals: MicroInstruction) -> None:
    cpu = machine_for(Instruction(Opcode.HALT))
    cpu.microprogram[0] = signals
    cpu.step_tick()
    check_equal(cpu.stop_reason, StopReason.MODEL_ERROR)
    check_equal((cpu.mpc, cpu.datapath.state.pc, cpu.datapath.state.ir), (0, 0, 0))


def test_same_instruction_uses_operation_from_signal_list() -> None:
    instruction = Instruction(Opcode.ADD, reg1=1, reg2=2, reg3=3)
    cpu = machine_for(instruction)
    cpu.datapath.registers.write(2, 9)
    cpu.datapath.registers.write(3, 4)
    cpu.run(max_ticks=2)
    signals = cpu.microprogram[cpu.mpc]
    signals[signals.index(AluOp.ADD)] = AluOp.SUB
    signals.reverse()
    record = cpu.step_tick()
    if record is None:
        pytest.fail("нет такта исполнения")
    check_equal(cpu.datapath.state.ir, encode(instruction))
    check_equal(cpu.datapath.registers.read(1), 5)
    check_equal(cpu.mpc, 0)
    signals.clear()
    check_equal(AluOp.SUB in record.signals, True)
    check_equal(AluOp.ADD in MICROPROGRAM[0x11], True)


def test_ir_write_is_independent_of_pmem_read() -> None:
    cpu = machine_for(Instruction(Opcode.HALT))
    cpu.microprogram[0].remove(Signal.IR_WE)
    record = cpu.step_tick()
    if record is None or record.event is None:
        pytest.fail("нет события выборки")
    check_equal(record.event.memory[0].value, encode(Instruction(Opcode.HALT)))
    check_equal((cpu.datapath.state.ir, cpu.datapath.state.pc), (0, 4))


@pytest.mark.parametrize(("disable_write", "expected"), [(True, 0), (False, 4)])
def test_ldw_write_enable_and_source(disable_write: bool, expected: int) -> None:
    cpu = machine_for(Instruction(Opcode.LDW, reg1=1, reg2=2, imm=4))
    cpu.datapath.dmem.write(4, 123)
    cpu.run(max_ticks=2)
    signals = cpu.microprogram[cpu.mpc]
    if disable_write:
        signals.remove(Signal.RF_WE)
    else:
        signals[signals.index(Writeback.DMEM)] = Writeback.ALU
    record = cpu.step_tick()
    if record is None or record.event is None:
        pytest.fail("нет события загрузки")
    check_equal(record.event.memory[0].value, 123)
    check_equal(cpu.datapath.registers.read(1), expected)


@pytest.mark.parametrize(("line", "flags"), [(Signal.Z_WE, (0, 1)), (Signal.C_WE, (1, 0))])
def test_flag_lines_are_independent(line: Signal, flags: tuple[int, int]) -> None:
    cpu = machine_for(Instruction(Opcode.ADD, reg1=1, reg2=2, reg3=3))
    cpu.datapath.registers.write(2, 0xFFFFFFFF)
    cpu.datapath.registers.write(3, 1)
    cpu.run(max_ticks=2)
    cpu.microprogram[cpu.mpc].remove(line)
    cpu.step_tick()
    check_equal((cpu.datapath.state.z, cpu.datapath.state.c), flags)


def test_eof_cancels_all_writes_in_same_tick() -> None:
    dp = Machine(ProgramImage(0, bytes(4))).datapath
    dp.dmem.write(0, 123)
    signals: MicroInstruction = [
        ReadA.REG1,
        ReadB.REG1,
        AluA.RF1,
        AluB.RF2,
        AluOp.ADD,
        Signal.IO_RD,
        Signal.Z_WE,
        Signal.DM_WR,
        MpcSel.FETCH,
    ]
    validate(signals)
    with pytest.raises(MachineFault, match="исчерпан"):
        dp.apply(signals)
    check_equal((dp.state.z, dp.dmem.read(0)), (0, 123))
