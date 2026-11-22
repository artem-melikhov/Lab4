import argparse
import sys
from pathlib import Path


def split_comment(line: str) -> tuple[str, str]:
    quote = ""
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif quote:
            if char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
        elif char == ";":
            text = line[index + 1 :].strip()
            return line[:index], ";" + (" " + text if text else "")
    return line, ""


def normalize_spaces(code: str) -> str:
    result: list[str] = []
    quote = ""
    escaped = False
    pending_space = False
    for char in code.strip():
        if quote:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char.isspace():
            pending_space = True
        else:
            if pending_space:
                result.append(" ")
                pending_space = False
            result.append(char)
            if char in {"'", '"'}:
                quote = char
    return "".join(result)


def format_source(source: str) -> str:
    lines: list[str] = []
    for raw_line in source.splitlines():
        code, comment = split_comment(raw_line)
        code = normalize_spaces(code)
        if code and not code.startswith(".") and not code.split(" ", 1)[0].endswith(":"):
            code = "    " + code
        if comment:
            code += ("  " if code else "") + comment
        lines.append(code)
    return "\n".join(lines).rstrip() + "\n" if any(lines) else ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--check", action="store_true", help="report changes without writing")
    args = parser.parse_args()
    paths: list[Path] = args.paths
    files: set[Path] = set()
    for path in paths:
        if not path.exists():
            parser.error(f"путь не существует: {path}")
        if path.is_dir():
            files.update(path.rglob("*.asm"))
        else:
            files.add(path)
    changed = 0
    for path in sorted(files):
        source = path.read_bytes().decode("utf-8")
        formatted = format_source(source)
        if source != formatted:
            changed += 1
            if args.check:
                sys.stdout.write(f"требуется форматирование: {path}\n")
            else:
                path.write_text(formatted, encoding="utf-8", newline="\n")
    sys.stdout.write(f"asm files: {len(files)}, changes: {changed}\n")
    return int(args.check and changed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
