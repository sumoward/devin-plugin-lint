"""Lint and auto-migrate Claude Code plugins / SKILL.md files for Devin CLI compatibility.

Addresses the two most common silent-skip failure modes when porting Claude Code
plugins to Devin CLI (e.g., zerotechdebt/ffflow#17 and #18):
1. Strict YAML frontmatter parsing in SKILL.md (unquoted ': ' inside scalar values
   such as `description: Foo: bar` causes Devin CLI to silently skip the skill).
2. Unset `${CLAUDE_PLUGIN_ROOT}` references in SKILL.md, hooks, or `.mcp.json`
   files that work in Claude Code but resolve empty in Devin CLI.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

FRONTMATTER_RE = re.compile(r"\A(?:\ufeff)?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
KV_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):[ \t]+(.+?)[ \t]*$")
CLAUDE_ROOT_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}|\$CLAUDE_PLUGIN_ROOT\b")
UNQUOTED_COLON_RE = re.compile(r":(?:\s|$)")


@dataclass
class Finding:
    file: str
    line: int
    code: str
    severity: str
    message: str
    fixable: bool = False


def _is_quoted(value: str) -> bool:
    if len(value) >= 2 and ((value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")):
        return True
    if value in ("|", ">", "|-", ">-", "|+", ">+"):
        return True
    if value.startswith("[") or value.startswith("{"):
        return True
    return False


def _yaml_double_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def lint_skill_markdown(path: Path, apply_fix: bool = False) -> tuple[list[Finding], bool]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    modified = False

    if text.startswith("\ufeff"):
        findings.append(
            Finding(
                file=str(path),
                line=1,
                code="DPL001",
                severity="error",
                message="UTF-8 BOM before '---' frontmatter breaks strict skill parsers",
                fixable=True,
            )
        )
        if apply_fix:
            text = text.lstrip("\ufeff")
            modified = True

    match = FRONTMATTER_RE.match(text)
    if not match:
        findings.append(
            Finding(
                file=str(path),
                line=1,
                code="DPL002",
                severity="error",
                message="Missing or malformed YAML frontmatter ('---' delimiters)",
                fixable=False,
            )
        )
    else:
        fm_body = match.group(1)
        fm_lines = fm_body.splitlines()
        new_fm_lines = list(fm_lines)
        seen_keys: set[str] = set()

        for idx, line in enumerate(fm_lines):
            lineno = idx + 2
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or line.startswith((" ", "\t")):
                continue
            kv = KV_LINE_RE.match(line)
            if not kv:
                continue
            key, val = kv.group(1), kv.group(2)
            seen_keys.add(key)
            if not _is_quoted(val) and UNQUOTED_COLON_RE.search(val):
                findings.append(
                    Finding(
                        file=str(path),
                        line=lineno,
                        code="DPL003",
                        severity="error",
                        message=f"Unquoted ': ' in YAML frontmatter '{key}:' causes Devin CLI to silently skip this skill",
                        fixable=True,
                    )
                )
                if apply_fix:
                    new_fm_lines[idx] = f"{key}: {_yaml_double_quote(val)}"
                    modified = True

        for required in ("name", "description"):
            if required not in seen_keys:
                findings.append(
                    Finding(
                        file=str(path),
                        line=1,
                        code="DPL004",
                        severity="warning",
                        message=f"Missing recommended frontmatter key '{required}'",
                        fixable=False,
                    )
                )

        if apply_fix and new_fm_lines != fm_lines:
            eol = "\r\n" if "\r\n" in text else "\n"
            rebuilt_fm = eol.join(new_fm_lines)
            text = text[: match.start(1)] + rebuilt_fm + text[match.end(1) :]

    # Scan full file for ${CLAUDE_PLUGIN_ROOT}
    for lineno, line in enumerate(text.splitlines(), start=1):
        if CLAUDE_ROOT_RE.search(line):
            findings.append(
                Finding(
                    file=str(path),
                    line=lineno,
                    code="DPL005",
                    severity="error",
                    message="Uses $CLAUDE_PLUGIN_ROOT / ${CLAUDE_PLUGIN_ROOT}, which is unset in Devin CLI",
                    fixable=True,
                )
            )

    if apply_fix and CLAUDE_ROOT_RE.search(text):
        text = CLAUDE_ROOT_RE.sub("${DEVIN_PLUGIN_ROOT:-.}", text)
        modified = True

    if apply_fix and modified:
        path.write_text(text, encoding="utf-8")

    return findings, modified


def lint_generic_text(path: Path, apply_fix: bool = False) -> tuple[list[Finding], bool]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    modified = False

    for lineno, line in enumerate(text.splitlines(), start=1):
        if CLAUDE_ROOT_RE.search(line):
            findings.append(
                Finding(
                    file=str(path),
                    line=lineno,
                    code="DPL005",
                    severity="error",
                    message="Uses $CLAUDE_PLUGIN_ROOT / ${CLAUDE_PLUGIN_ROOT}, which is unset in Devin CLI",
                    fixable=True,
                )
            )

    if apply_fix and CLAUDE_ROOT_RE.search(text):
        text = CLAUDE_ROOT_RE.sub("${DEVIN_PLUGIN_ROOT:-.}", text)
        path.write_text(text, encoding="utf-8")
        modified = True

    return findings, modified


def iter_target_files(paths: Iterable[Path]) -> list[Path]:
    targets: list[Path] = []
    skip_dirs = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
    for root in paths:
        if root.is_file():
            targets.append(root)
            continue
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if any(part in skip_dirs for part in p.parts):
                continue
            if not p.is_file():
                continue
            if p.name.upper() == "SKILL.MD" or p.name in (".mcp.json", "plugin.json", "hooks.json"):
                targets.append(p)
    return targets


def lint_paths(paths: Iterable[Path], apply_fix: bool = False) -> tuple[list[Finding], list[str]]:
    all_findings: list[Finding] = []
    fixed_files: list[str] = []
    for path in iter_target_files(paths):
        if path.name.upper() == "SKILL.MD":
            findings, changed = lint_skill_markdown(path, apply_fix=apply_fix)
        else:
            findings, changed = lint_generic_text(path, apply_fix=apply_fix)
        all_findings.extend(findings)
        if changed:
            fixed_files.append(str(path))
    return all_findings, fixed_files


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="devin-plugin-lint",
        description="Lint and auto-migrate Claude Code plugins & SKILL.md files for Devin CLI compatibility",
    )
    p.add_argument("paths", nargs="*", type=Path, default=[Path(".")], help="Files or plugin directories to lint")
    p.add_argument("--fix", action="store_true", help="Auto-fix YAML quoting, BOM, and ${CLAUDE_PLUGIN_ROOT} issues")
    p.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    findings, fixed = lint_paths(args.paths, apply_fix=args.fix)
    errors = [f for f in findings if f.severity == "error"]

    if args.as_json:
        print(
            json.dumps(
                {
                    "findings": [asdict(f) for f in findings],
                    "fixed_files": fixed,
                    "error_count": len(errors),
                },
                indent=2,
            )
        )
    else:
        if not findings:
            print("OK: no Devin CLI plugin compatibility issues found.")
        else:
            for f in findings:
                tag = "FIXABLE" if f.fixable else "MANUAL"
                print(f"{f.file}:{f.line}: [{f.code}/{f.severity}/{tag}] {f.message}")
            if fixed:
                print(f"\nAuto-fixed {len(fixed)} file(s): {', '.join(fixed)}")

    if args.fix:
        # Re-check after fixing to report remaining unfixed errors.
        remaining, _ = lint_paths(args.paths, apply_fix=False)
        return 1 if any(f.severity == "error" for f in remaining) else 0
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
