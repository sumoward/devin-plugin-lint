"""Lint plugins and SKILL.md files for Devin CLI compatibility."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

FRONTMATTER_START_RE = re.compile(r"\A\ufeff?[ \t\r\n]*---(?=[ \t\r\n]|\Z)")
FRONTMATTER_OPEN_RE = re.compile(r"\A\ufeff?[ \t\r\n]*---[ \t]*(?:\r\n?|\n)")
FRONTMATTER_CLOSE_RE = re.compile(r"(?<=[\r\n])---[ \t]*(?:\r\n?|\n|\Z)")
LINE_END_RE = re.compile(r"(\r\n?|\n)")
KV_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)[ \t]*:[ \t]+(.+?)[ \t]*$")
EMPTY_KEY_RE = re.compile(r"^(name|description)[ \t]*:[ \t]*(?:#.*)?$")
CLAUDE_ROOT_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}|\$CLAUDE_PLUGIN_ROOT\b")
UNQUOTED_COLON_RE = re.compile(r":(?:[ \t]|$)")
INLINE_COMMENT_RE = re.compile(r"[ \t]+#")
QUOTED_RES = {'"': re.compile(r'"(?:[^"\\]|\\.)*"', re.S), "'": re.compile(r"'(?:[^']|'')*'")}
FLOW_TOKEN_RE = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[ \t\n]#[^\n]*|[\[\]{}]""")
TRAILING_RE = re.compile(r"[ \t]*(?:#.*)?")
BLOCK_HEADER_RE = re.compile(r"[|>][+-]?[1-9]?[+-]?(?:[ \t]+#.*)?")
RESERVED_START_RE = re.compile(r"[`@%,\]}]|[-?:](?:[ \t]|$)|[&*](?:[ \t*&]|$)")
NESTED_OPEN_RE = re.compile(
    r"""[ \t]*(?:[-?][ \t]+)*(?:[&!][^ \t]*[ \t]+)*"""
    r"""(?:(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^ \t#"'\[{&!|>-](?:[^:]|:(?![ \t]))*?)[ \t]*:[ \t]+)?"""
    r"""(?:[&!][^ \t]*[ \t]+)*(?=["'\[{])"""
)
# A value made only of list markers, anchors and tags, so its text starts on a later line.
NO_TEXT_RE = re.compile(r"(?:(?:[-?]|[&!][^ \t]*)(?:[ \t]+|$))*(?:#.*)?")
PLAIN_OPEN_RE = re.compile(r"""([ \t]*)(-[ \t]+)?([^ \t#"'\[{&!-][^:]*?:(?=[ \t]|$)[ \t]*)?(.*)""")
NON_STRING_VALUE_RE = re.compile(r"[ \t]*(?:-(?:[ \t]|$)|[^ \t\"'|>\[{][^#]*?:(?:[ \t]|$))")
JSON_NAMES = {".mcp.json", "plugin.json", "hooks.json"}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}


@dataclass
class Finding:
    file: str
    line: int
    code: str
    severity: str
    message: str
    fixable: bool = False


@dataclass
class ScanResult:
    findings: list[Finding]
    fixed_files: list[str]
    scanned_files: int


def _operational_error(path: Path, message: str) -> Finding:
    return Finding(str(path), 1, "DPL000", "error", message)


def _continuation(lines: list[str], start: int) -> list[str]:
    """Return the indented lines that continue the value on the line before ``start``."""
    found = []
    for line in lines[start:]:
        if line.strip() and not line.startswith((" ", "\t")):
            break
        if line.strip() and not line.lstrip().startswith("#"):
            found.append(line)
    return found


def _enclosed_length(text: str) -> int | None:
    """Return the length of the quoted scalar or flow collection opening ``text``, if it closes."""
    if text[0] in QUOTED_RES:
        match = QUOTED_RES[text[0]].match(text)
        return match.end() if match else None
    depth = 0
    for token in FLOW_TOKEN_RE.finditer(text):
        if token.group() in ("[", "{"):
            depth += 1
        elif token.group() in ("]", "}"):
            depth -= 1
            if not depth:
                return token.end()
    return None


def _lint_skill_markdown(path: Path, text: str, apply_fix: bool) -> tuple[list[Finding], str]:
    findings: list[Finding] = []

    if text.startswith("\ufeff"):
        findings.append(
            Finding(
                file=str(path),
                line=1,
                code="DPL001",
                severity="error",
                message="Leading UTF-8 BOM can interfere with strict skill parsers",
                fixable=True,
            )
        )
        if apply_fix:
            text = text[1:]

    if not FRONTMATTER_START_RE.match(text):
        return findings, text

    opening = FRONTMATTER_OPEN_RE.match(text)
    closing = FRONTMATTER_CLOSE_RE.search(text, opening.end()) if opening else None
    if not opening or not closing:
        findings.append(
            Finding(
                file=str(path),
                line=1,
                code="DPL002",
                severity="error",
                message="Malformed YAML frontmatter (expected opening and closing '---' delimiters)",
                fixable=False,
            )
        )
        return findings, text

    fm_parts = LINE_END_RE.split(text[opening.end() : closing.start()])
    lines = fm_parts[0::2]
    first_line = len(LINE_END_RE.findall(text[: opening.end()])) + 1
    seen_keys: set[str] = set()
    skip_to = 0
    text_indent = None  # Lines indented further than this belong to a plain or block scalar.

    def report(number: int, message: str, fixable: bool) -> None:
        findings.append(Finding(str(path), first_line + number, "DPL003", "error", message, fixable))

    for number, line in enumerate(lines):
        if number < skip_to:
            continue
        if text_indent is not None and line.strip() and len(line) - len(line.lstrip(" \t")) <= text_indent:
            text_indent = None
        empty = EMPTY_KEY_RE.fullmatch(line)
        if empty:
            key = empty.group(1)
            nested = _continuation(lines, number + 1)
            if not nested and number + 1 < len(lines) and lines[number + 1].startswith("- "):
                nested = [lines[number + 1]]
            if nested:
                seen_keys.add(key)
                if NON_STRING_VALUE_RE.match(nested[0]):
                    report(number, f"YAML reads frontmatter '{key}:' as a list or mapping instead of text", False)
            continue
        kv = KV_LINE_RE.fullmatch(line)
        if not kv:
            if text_indent is not None:
                continue
            nested_value = NESTED_OPEN_RE.match(line)
            if nested_value:
                rest = "\n".join([line[nested_value.end() :], *lines[number + 1 :]])
                skip_to = number + rest[: _enclosed_length(rest) or 0].count("\n") + 1
                continue
            indent, dash, key, value = PLAIN_OPEN_RE.fullmatch(line).groups()
            if not NO_TEXT_RE.fullmatch(value):
                if key:
                    text_indent = len(indent) + len(dash or "")
                else:
                    text_indent = len(indent) if dash else len(indent) - 1
            continue
        key, value = kv.groups()
        if not value.strip() or value.startswith("#"):
            continue
        seen_keys.add(key)
        opener = NESTED_OPEN_RE.match(line) if value.startswith(("&", "!")) else None
        if opener and line[opener.end()] in "\"'":
            rest = "\n".join([line[opener.end() :], *lines[number + 1 :]])
            length = _enclosed_length(rest)
            if length is not None:
                skip_to = number + rest[:length].count("\n") + 1
                if TRAILING_RE.fullmatch(rest[length:].split("\n", 1)[0]):
                    continue
        if not value.startswith(('"', "'", "[", "{")) and not NO_TEXT_RE.fullmatch(value):
            text_indent = 0
        comment = INLINE_COMMENT_RE.search(value)
        scalar = value[: comment.start()] if comment else value
        unreadable = f"YAML cannot read frontmatter '{key}:' as written, so Devin CLI may not load this skill"

        if value.startswith(('"', "'", "[", "{")):
            rest = "\n".join([value, *lines[number + 1 :]])
            length = _enclosed_length(rest)
            if length is None:
                report(number, unreadable, False)
                continue
            spanned = rest[:length].count("\n")
            skip_to = number + spanned + 1
            tail = rest[length:].split("\n", 1)[0]
            is_text_key = key in ("name", "description") and value[0] in "[{"
            if TRAILING_RE.fullmatch(tail) and not is_text_key:
                continue
            fixable = value[0] in "[{" and not spanned and not _continuation(lines, number + 1)
            report(number, unreadable, fixable)
        elif value.startswith(("|", ">")) and BLOCK_HEADER_RE.fullmatch(value):
            continue
        else:
            reserved = RESERVED_START_RE.match(value) or value.startswith(("|", ">"))
            if not reserved and value.startswith(("&", "*", "!")):
                continue
            continued = _continuation(lines, number + 1)
            if reserved:
                message = unreadable
            elif UNQUOTED_COLON_RE.search(scalar):
                message = f"Unquoted ': ' in YAML frontmatter '{key}:' can prevent Devin CLI from loading this skill"
            elif any(UNQUOTED_COLON_RE.search(INLINE_COMMENT_RE.split(more)[0]) for more in continued):
                report(number, f"Unquoted ': ' in a continuation line of YAML frontmatter '{key}:'", False)
                continue
            else:
                continue
            report(number, message, not continued)
            if continued:
                continue

        if apply_fix and findings[-1].fixable:
            if value.startswith(("[", "{")):
                # A " #" inside a quoted item is text, not the start of a comment.
                hashes = (t.start() for t in FLOW_TOKEN_RE.finditer(value) if t.group()[0] in " \t")
                scalar = value[: next(hashes, len(value))].rstrip(" \t")
            start = kv.start(2)
            fm_parts[number * 2] = line[:start] + json.dumps(scalar, ensure_ascii=False) + line[start + len(scalar) :]

    for required in ("name", "description"):
        if required not in seen_keys:
            findings.append(
                Finding(
                    file=str(path),
                    line=1,
                    code="DPL004",
                    severity="warning",
                    message=f"Missing recommended frontmatter key '{required}'",
                )
            )
    return findings, text[: opening.end()] + "".join(fm_parts) + text[closing.start() :]


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not a JSON value")


def _lint_file(path: Path, apply_fix: bool) -> tuple[list[Finding], bool]:
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [_operational_error(path, f"Cannot read UTF-8 file: {exc}")], False

    findings: list[Finding] = []
    updated = text
    if path.name.upper() == "SKILL.MD":
        findings, updated = _lint_skill_markdown(path, text, apply_fix)
    elif path.name in JSON_NAMES:
        try:
            json.loads(text, parse_constant=_reject_json_constant)
        except json.JSONDecodeError as exc:
            findings.append(Finding(str(path), exc.lineno, "DPL006", "error", f"Invalid JSON: {exc.msg}"))
        except (ValueError, RecursionError) as exc:
            findings.append(Finding(str(path), 1, "DPL006", "error", f"Cannot parse JSON: {exc}"))

    for lineno, line in enumerate(text.splitlines(), start=1):
        if CLAUDE_ROOT_RE.search(line):
            findings.append(
                Finding(
                    file=str(path),
                    line=lineno,
                    code="DPL005",
                    severity="warning",
                    message=(
                        "Review whether $CLAUDE_PLUGIN_ROOT / ${CLAUDE_PLUGIN_ROOT} is in a supported Devin CLI "
                        "context (hooks or braced references in Claude-layout .mcp.json); it may be unset elsewhere"
                    ),
                )
            )

    if updated == text:
        return findings, False
    try:
        _atomic_write(path, updated)
    except OSError as exc:
        findings.append(_operational_error(path, f"Cannot write fix: {exc}"))
        return findings, False
    return findings, True


def _atomic_write(path: Path, text: str) -> None:
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise OSError("Refusing to replace a non-regular file")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text.encode("utf-8"))
        temporary.chmod(mode & 0o777)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _target_files(paths: Iterable[Path]) -> tuple[list[Path], list[Finding]]:
    targets: dict[Path, Path] = {}
    findings: list[Finding] = []

    def add_file(path: Path) -> None:
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            findings.append(_operational_error(path, f"Cannot resolve path: {exc}"))
        else:
            targets[resolved] = min(path, targets.get(resolved, path))

    def walk_error(exc: OSError) -> None:
        findings.append(_operational_error(Path(exc.filename or "."), f"Cannot scan directory: {exc}"))

    for root in paths:
        try:
            mode = root.lstat().st_mode
        except OSError as exc:
            findings.append(_operational_error(root, f"Cannot access path: {exc}"))
            continue
        if stat.S_ISREG(mode):
            add_file(root)
            continue
        if stat.S_ISLNK(mode):
            findings.append(_operational_error(root, "Refusing to follow an explicit symlink"))
            continue
        if not stat.S_ISDIR(mode):
            findings.append(_operational_error(root, "Expected a regular file or directory"))
            continue
        for directory, dirs, files in os.walk(root, onerror=walk_error, followlinks=False):
            parent = Path(directory)
            keep = []
            for name in sorted(dirs):
                if name in SKIP_DIRS:
                    continue
                try:
                    if not (parent / name).is_symlink():
                        keep.append(name)
                except OSError as exc:
                    findings.append(_operational_error(parent / name, f"Cannot inspect directory: {exc}"))
            dirs[:] = keep
            for name in sorted(files):
                if name.upper() != "SKILL.MD" and name not in JSON_NAMES:
                    continue
                path = parent / name
                try:
                    if not stat.S_ISREG(path.lstat().st_mode):
                        continue
                except OSError as exc:
                    findings.append(_operational_error(path, f"Cannot inspect file: {exc}"))
                    continue
                add_file(path)
    return sorted(targets.values()), findings


def _scan_paths(paths: Iterable[Path], apply_fix: bool = False) -> ScanResult:
    targets, all_findings = _target_files(paths)
    fixed_files: list[str] = []
    for path in targets:
        findings, changed = _lint_file(path, apply_fix)
        all_findings.extend(findings)
        if changed:
            fixed_files.append(str(path))
    return ScanResult(all_findings, fixed_files, len(targets))


def lint_paths(paths: Iterable[Path], apply_fix: bool = False) -> tuple[list[Finding], list[str]]:
    result = _scan_paths(paths, apply_fix)
    return result.findings, result.fixed_files


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="devin-plugin-lint",
        description="Lint plugin files and optionally fix SKILL.md files for Devin CLI compatibility",
    )
    p.add_argument("paths", nargs="*", type=Path, help="Files or plugin directories to lint")
    p.add_argument("--fix", action="store_true", help="Auto-fix leading BOMs and simple YAML quoting issues in SKILL.md")
    p.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    literal_paths = []
    if "--" in argv:
        separator = argv.index("--")
        argv, literal_paths = argv[:separator], argv[separator + 1 :]
    args = build_parser().parse_intermixed_args(argv)
    args.paths.extend(Path(path) for path in literal_paths)
    if not args.paths:
        args.paths = [Path(".")]
    initial = _scan_paths(args.paths, apply_fix=args.fix)
    result = _scan_paths(args.paths) if args.fix else initial
    if args.fix:
        result.findings.extend(
            f for f in initial.findings if f.code == "DPL000" and f not in result.findings
        )
    error_count = sum(f.severity == "error" for f in result.findings)

    if args.as_json:
        print(
            json.dumps(
                {
                    "findings": [asdict(f) for f in result.findings],
                    "fixed_files": initial.fixed_files,
                    "error_count": error_count,
                    "scanned_files": result.scanned_files,
                },
                indent=2,
            )
        )
    else:
        if not result.findings and not result.scanned_files:
            print("OK: 0 target files scanned.")
        elif not result.findings:
            print("OK: no Devin CLI plugin compatibility issues found.")
        else:
            for f in result.findings:
                tag = "FIXABLE" if f.fixable else "MANUAL"
                print(f"{f.file}:{f.line}: [{f.code}/{f.severity}/{tag}] {f.message}")
        if initial.fixed_files:
            print(f"\nAuto-fixed {len(initial.fixed_files)} file(s): {', '.join(initial.fixed_files)}")
    return 1 if error_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
