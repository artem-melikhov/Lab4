import argparse
import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TextIO

from datapath import DataPath, DataPathEvent, DatapathRegisters, MachineFault, StopReason
from image import ProgramImage
from isa import decode, disassemble, register_name
from microcode import (
    MICROPROGRAM,
    OPCODE_LUT,
    ROM_SIZE,
    MicroInstruction,
    MpcSel,
    NextAddr,
    Signal,
    select,
    signal_name,
    validate,
)


@dataclass(frozen=True)
class TickRecord:
    tick: int
    address: int
    mpc_before: int
    mpc_after: int
    signals: MicroInstruction
    before: DatapathRegisters
    after: DatapathRegisters
    registers: tuple[int, ...]
    event: DataPathEvent | None
    condition: bool | None
    retired: bool
    instructions: int
    stop_reason: StopReason | None
    fault_detail: str | None
    input_remaining: int
    source: str | None

    def render(self) -> str:
        state = self.after

        if self.mpc_before == 0:
            mnemonic = "<fetch>"
        else:
            try:
                mnemonic = disassemble(decode(state.ir), self.address)
            except ValueError:
                mnemonic = "<invalid>"

        signals = ",".join(signal_name(s) for s in self.signals) or "-"
        registers = " ".join(
            f"{register_name(index)}={value:08X}" for index, value in enumerate(self.registers)
        )
        memory = io = result = write = "-"

        if self.event is not None:
            accesses = []

            for access in self.event.memory:
                operation = "W" if access.write else "R"
                digits = access.width * 2
                accesses.append(
                    f"{access.name}.{operation}{access.width}@{access.address:08X}={access.value:0{digits}X}"
                )

            if accesses:
                memory = ",".join(accesses)
            if self.event.io is not None:
                port = self.event.io
                io = f"{'OUT' if port.write else 'IN'}{port.port}={port.value:02X}"
            if self.event.alu_result is not None:
                item = self.event.alu_result
                result = f"{item.value:08X}/C{item.carry}/Z{item.zero}"
            if self.event.register_write is not None:
                index, value = self.event.register_write
                write = f"{register_name(index)}={value:08X}"

        condition = "-" if self.condition is None else str(int(self.condition))
        source = json.dumps(self.source, ensure_ascii=True) if self.source is not None else "-"

        header = (
            f"tick={self.tick:06d} ip={self.address:08X} pc={state.pc:08X} ir={state.ir:08X} "
            f"mpc={self.mpc_before:02X}->{self.mpc_after:02X} op={mnemonic}"
        )

        control = (
            f"  sig={signals} cond={condition} retire={int(self.retired)} "
            f"instructions={self.instructions} stop={self.stop_reason or '-'} "
            f"fault={self.fault_detail or '-'} src={source}"
        )

        flags = f"  C={self.before.c}->{state.c} Z={self.before.z}->{state.z}"

        register_file = f"  {registers}"
        events = f"  alu={result} rf={write} mem={memory} io={io} input_left={self.input_remaining}"

        lines = [header, control, flags, register_file, events]

        return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class RunResult:
    output: bytes
    stop_reason: StopReason
    ticks: int
    instructions: int
    fault_detail: str | None

    def statistics(self) -> dict[str, str | int | None]:
        return {
            "stop_reason": self.stop_reason.value,
            "ticks": self.ticks,
            "instructions": self.instructions,
            "fault_detail": self.fault_detail,
        }


class Machine:
    def __init__(
        self,
        image: ProgramImage,
        input_bytes: bytes = b"",
        pmem_size: int = 65536,
        dmem_size: int = 65536,
        microprogram: list[MicroInstruction] | None = None,
        source_map: dict[int, str] | None = None,
    ) -> None:
        self.datapath = DataPath(image, input_bytes, pmem_size=pmem_size, dmem_size=dmem_size)
        if microprogram is None:
            microprogram = MICROPROGRAM
        if len(microprogram) != ROM_SIZE:
            raise ValueError("недопустимый размер памяти микропрограмм")
        self.microprogram = [row.copy() for row in microprogram]
        self.source_map = dict(source_map or {})
        self.mpc = 0
        self.ticks = 0
        self.instructions = 0
        self.stop_reason: StopReason | None = None
        self.fault_detail: str | None = None

    @property
    def stopped(self) -> bool:
        return self.stop_reason is not None

    def _next_mpc(
        self, signals: MicroInstruction, old: DatapathRegisters
    ) -> tuple[int, bool | None]:
        predicate = None
        if Signal.IF_Z in signals:
            predicate = bool(old.z)
        elif Signal.IF_NZ in signals:
            predicate = not old.z

        # Выбором входа MUX управляет один сигнал. При ложном условии идём дальше.
        mode = MpcSel.NEXT if predicate is False else select(signals, MpcSel)
        if mode == MpcSel.DISPATCH:
            try:
                decode(old.ir)
            except ValueError as error:
                raise MachineFault("недопустимая машинная инструкция") from error
            return OPCODE_LUT[old.ir >> 24], predicate
        if mode == MpcSel.FETCH:
            return 0, predicate
        if mode == MpcSel.NEXT:
            return (self.mpc + 1) & 0xFF, predicate
        if mode == MpcSel.JUMP:
            return select(signals, NextAddr).address, predicate
        return self.mpc, predicate

    def step_tick(self) -> TickRecord | None:
        if self.stopped:
            return None

        before = replace(self.datapath.state)
        mpc = self.mpc
        signals = self.microprogram[mpc].copy()
        event = None
        predicate = None
        retired = False

        try:
            try:
                validate(signals)
            except ValueError as error:
                raise MachineFault("недопустимый микрокод") from error

            if Signal.TRAP in signals:
                raise MachineFault("недопустимый микрокод")

            next_mpc, predicate = self._next_mpc(signals, before)
            event = self.datapath.apply(signals)
            self.mpc = next_mpc
            retired = MpcSel.FETCH in signals or Signal.HALT in signals
            self.instructions += int(retired)
            if Signal.HALT in signals:
                self.stop_reason = StopReason.HALT

        except MachineFault as error:
            self.stop_reason = error.stop_reason
            self.fault_detail = error.detail

        self.ticks += 1
        address = before.pc if mpc == 0 else before.pc - 4

        return TickRecord(
            self.ticks,
            address,
            mpc,
            self.mpc,
            signals,
            before,
            replace(self.datapath.state),
            self.datapath.registers.snapshot(),
            event,
            predicate,
            retired,
            self.instructions,
            self.stop_reason,
            self.fault_detail,
            len(self.datapath.ports.input_bytes) - self.datapath.ports.position,
            self.source_map.get(address),
        )

    def run(self, max_ticks: int = 100000, trace: TextIO | None = None) -> RunResult:
        """Выполняет программу до остановки или лимита тактов"""
        if max_ticks < 0:
            raise ValueError("max_ticks не может быть отрицательным")
        while not self.stopped and self.ticks < max_ticks:
            record = self.step_tick()
            if trace is not None and record is not None:
                trace.write(record.render())
        return RunResult(
            self.datapath.ports.output,
            self.stop_reason or StopReason.TICK_LIMIT,
            self.ticks,
            self.instructions,
            self.fault_detail,
        )


def read_source_map(path: Path) -> dict[int, str]:
    raw: object = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(raw, dict):
        raise ValueError("карта исходных строк должна быть объектом JSON")
    result = {}

    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("ключи и значения карты исходных строк должны быть строками")
        address = int(key, 0)
        if not 0 <= address < (1 << 32) or address % 4:
            raise ValueError("недопустимый адрес в карте исходных строк")
        result[address] = value
    return result


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument("image", type=Path)
    parser.add_argument("input", nargs="?", type=Path)
    parser.add_argument("--max-ticks", type=int, default=100000)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--map", type=Path, dest="source_map")
    parser.add_argument("--pmem-size", type=int, default=65536)
    parser.add_argument("--dmem-size", type=int, default=65536)

    args = parser.parse_args()

    try:
        image = ProgramImage.from_bytes(args.image.read_bytes())
        input_bytes = args.input.read_bytes() if args.input is not None else b""
        source_map = read_source_map(args.source_map) if args.source_map is not None else None

        machine = Machine(
            image,
            input_bytes,
            pmem_size=args.pmem_size,
            dmem_size=args.dmem_size,
            source_map=source_map,
        )

        if args.log is not None:
            with args.log.open("w", encoding="utf-8") as trace:
                result = machine.run(args.max_ticks, trace=trace)
        else:
            result = machine.run(args.max_ticks)

        sys.stdout.buffer.write(result.output)
        sys.stdout.buffer.flush()
        if args.stats:
            sys.stdout.write(
                "\n" + json.dumps(result.statistics(), ensure_ascii=False, sort_keys=True) + "\n"
            )

        return {
            StopReason.HALT: 0,
            StopReason.INPUT_EXHAUSTED: 0,
            StopReason.TICK_LIMIT: 1,
            StopReason.MODEL_ERROR: 2,
        }[result.stop_reason]
    except (OSError, ValueError) as error:
        sys.stderr.write(f"ошибка: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
