from __future__ import annotations

import json
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from devin_plugin_lint import __version__
from devin_plugin_lint.cli import lint_paths, main


def test_package_version_matches_distribution_metadata():
    assert __version__ == version("devin-plugin-lint")


def test_detects_and_fixes_unquoted_colon_in_frontmatter(tmp_path: Path):
    skill = tmp_path / "SKILL.md"
    skill.write_text(
        "---\nname: my-skill\ndescription: Workflow helper: runs checks and formats code\n---\n\nBody.\n",
        encoding="utf-8",
    )

    findings, _ = lint_paths([skill], apply_fix=False)
    assert [f.code for f in findings] == ["DPL003"]

    rc = main(["--fix", str(skill)])
    assert rc == 0
    updated = skill.read_text(encoding="utf-8")
    assert 'description: "Workflow helper: runs checks and formats code"' in updated

    after, _ = lint_paths([skill], apply_fix=False)
    assert after == []


def test_detects_and_fixes_claude_plugin_root_and_bom(tmp_path: Path):
    skill = tmp_path / "SKILL.md"
    skill.write_text(
        "\ufeff---\nname: claude-port\ndescription: Ported skill\n---\n\nRun ${CLAUDE_PLUGIN_ROOT}/bin/run.sh\n",
        encoding="utf-8",
    )
    mcp = tmp_path / ".mcp.json"
    mcp.write_text(
        json.dumps({"mcpServers": {"demo": {"command": "${CLAUDE_PLUGIN_ROOT}/server"}}}),
        encoding="utf-8",
    )

    findings, _ = lint_paths([tmp_path], apply_fix=False)
    codes = sorted(f.code for f in findings)
    assert codes == ["DPL001", "DPL005", "DPL005"]

    rc = main(["--fix", str(tmp_path)])
    assert rc == 0
    assert not skill.read_text(encoding="utf-8").startswith("\ufeff")
    assert "${CLAUDE_PLUGIN_ROOT}" in skill.read_text(encoding="utf-8")
    assert "${CLAUDE_PLUGIN_ROOT}" in mcp.read_text(encoding="utf-8")


def test_json_output_and_clean_skill(tmp_path: Path, capsys):
    skill = tmp_path / "SKILL.md"
    skill.write_text(
        '---\nname: clean-skill\ndescription: "Already quoted: safe for Devin CLI"\n---\n\nHello.\n',
        encoding="utf-8",
    )
    rc = main(["--json", str(skill)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_count"] == 0
    assert payload["findings"] == []


def test_claude_root_is_advisory_and_never_rewritten(tmp_path, capsys):
    hooks = tmp_path / "hooks.json"
    original = '{"command": "$CLAUDE_PLUGIN_ROOT/bin/run ${CLAUDE_PLUGIN_ROOT}/config"}\r\n'
    hooks.write_bytes(original.encode("utf-8"))

    assert main(["--fix", "--json", str(hooks)]) == 0
    result = json.loads(capsys.readouterr().out)
    finding, = result["findings"]
    assert (finding["code"], finding["severity"], finding["fixable"]) == ("DPL005", "warning", False)
    assert "hooks" in finding["message"]
    assert "Claude-layout .mcp.json" in finding["message"]
    assert "unset" in finding["message"]
    assert result["error_count"] == 0
    assert result["fixed_files"] == []
    assert hooks.read_bytes() == original.encode("utf-8")


@pytest.mark.parametrize("description", ['"Foo: bar" # note: saved', "'Foo: bar' # note: saved", "Foo # note: saved"])
def test_ignores_colons_in_quoted_scalars_and_inline_comments(tmp_path, description):
    skill = tmp_path / "SKILL.md"
    original = f"---\nname: demo\ndescription: {description}\n---\n"
    skill.write_text(original, encoding="utf-8")

    assert lint_paths([skill], apply_fix=True) == ([], [])
    assert skill.read_text(encoding="utf-8") == original


def test_fix_preserves_inline_comment_and_exact_line_endings(tmp_path):
    skill = tmp_path / "SKILL.md"
    original = b"\xef\xbb\xbf---\r\nname: demo\r\ndescription: Foo: bar\t # note: saved\r\n---\r\nBody.\nLast line."
    skill.write_bytes(original)

    assert main(["--fix", str(skill)]) == 0
    assert skill.read_bytes() == original[3:].replace(b"Foo: bar", b'"Foo: bar"')
    assert lint_paths([skill], apply_fix=True) == ([], [])


def test_checks_and_fixes_cr_only_frontmatter_without_changing_line_endings(tmp_path):
    skill = tmp_path / "SKILL.md"
    original = b"---\rname: demo\rdescription: Foo: bar # note\r---\rBody.\r"
    valid = original.replace(b"Foo: bar", b'"Foo: bar"')
    skill.write_bytes(valid)
    assert lint_paths([skill]) == ([], [])

    skill.write_bytes(original)
    findings, _ = lint_paths([skill])
    assert [(f.code, f.line) for f in findings] == [("DPL003", 3)]
    assert main(["--fix", str(skill)]) == 0
    assert skill.read_bytes() == valid


def test_invalid_utf8_is_an_operational_error_and_is_not_written(tmp_path, capsys):
    skill = tmp_path / "SKILL.md"
    original = b"\xef\xbb\xbf---\nname: demo\ndescription: Foo: bar\n---\n\xff\n"
    skill.write_bytes(original)

    assert main(["--fix", "--json", str(skill)]) == 1
    result = json.loads(capsys.readouterr().out)
    finding, = result["findings"]
    assert (finding["code"], finding["severity"], finding["fixable"]) == ("DPL000", "error", False)
    assert result["error_count"] == 1
    assert result["scanned_files"] == 1
    assert result["fixed_files"] == []
    assert skill.read_bytes() == original


def test_reports_unreadable_file_and_continues_scanning(tmp_path, monkeypatch, capsys):
    blocked = tmp_path / "SKILL.md"
    blocked.write_bytes(b"")
    hooks = tmp_path / "hooks.json"
    hooks.write_bytes(b"{\n")
    read_bytes = Path.read_bytes

    def read_with_permission_error(path):
        if path == blocked:
            raise PermissionError("denied for test")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read_with_permission_error)

    assert main(["--json", str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["scanned_files"] == 2
    assert [(f["file"], f["code"]) for f in result["findings"]] == [
        (str(blocked), "DPL000"),
        (str(hooks), "DPL006"),
    ]


def test_failed_atomic_replace_leaves_original_and_cleans_temporary_file(tmp_path, monkeypatch, capsys):
    skill = tmp_path / "SKILL.md"
    original = b"\xef\xbb\xbfA skill body.\n"
    skill.write_bytes(original)

    def fail_replace(source, destination):
        assert source.parent == destination.parent == tmp_path
        assert source.read_bytes() == b"A skill body.\n"
        raise PermissionError("denied for test")

    monkeypatch.setattr(os, "replace", fail_replace)

    assert main(["--fix", "--json", str(skill)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert {f["code"] for f in result["findings"]} == {"DPL000", "DPL001"}
    assert result["error_count"] == 2
    assert result["fixed_files"] == []
    assert list(tmp_path.iterdir()) == [skill]
    assert skill.read_bytes() == original


def test_recursive_scan_skips_symlinks_and_explicit_fix_refuses_them(tmp_path, capsys):
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    shared = tmp_path / "shared"
    shared.mkdir()
    skill = shared / "SKILL.md"
    original = b"\xef\xbb\xbfA shared skill body.\n"
    skill.write_bytes(original)
    file_link = plugin / "SKILL.md"
    dir_link = plugin / "linked-skills"
    try:
        file_link.symlink_to(skill)
        dir_link.symlink_to(shared, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Cannot create symlinks on this host: {exc}")

    assert main(["--fix", "--json", str(plugin)]) == 0
    assert json.loads(capsys.readouterr().out)["scanned_files"] == 0
    assert main(["--fix", "--json", str(file_link), str(dir_link)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert [f["code"] for f in result["findings"]] == ["DPL000", "DPL000"]
    assert result["scanned_files"] == 0
    assert result["fixed_files"] == []
    assert file_link.is_symlink()
    assert dir_link.is_symlink()
    assert skill.read_bytes() == original


def test_missing_explicit_path_is_an_error(tmp_path, capsys):
    missing = tmp_path / "missing"

    assert main(["--json", str(missing)]) == 1
    result = json.loads(capsys.readouterr().out)
    finding, = result["findings"]
    assert (finding["file"], finding["code"], finding["severity"]) == (str(missing), "DPL000", "error")
    assert result["scanned_files"] == 0


def test_double_dash_treats_flag_like_filename_as_literal(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("--fix").write_text("$CLAUDE_PLUGIN_ROOT\n", encoding="utf-8")
    original = b"\xef\xbb\xbfA skill body.\n"
    Path("SKILL.md").write_bytes(original)

    assert main(["--", "--fix"]) == 0
    assert capsys.readouterr().out.startswith("--fix:1: [DPL005/warning/MANUAL]")
    assert Path("SKILL.md").read_bytes() == original


def test_discovery_prunes_below_root_and_deduplicates_overlapping_inputs(tmp_path, capsys):
    plugin = tmp_path / "build" / "my-plugin"
    skills = plugin / "skills"
    skills.mkdir(parents=True)
    skill = skills / "skill.md"
    skill.write_text("---\nname: demo\ndescription: Foo: bar\n---\n", encoding="utf-8")
    (plugin / ".mcp.json").write_text("{\n", encoding="utf-8")
    generated = plugin / "build"
    generated.mkdir()
    (generated / "SKILL.md").write_text("---\n", encoding="utf-8")

    assert main([str(skills), "--json", str(skill), str(plugin)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["scanned_files"] == 2
    assert [f["code"] for f in result["findings"]] == ["DPL006", "DPL003"]


def test_body_only_skill_is_allowed(tmp_path):
    skill = tmp_path / "SKILL.md"
    skill.write_text("A skill body.\n\n---\nA horizontal rule above.\n", encoding="utf-8")

    assert lint_paths([skill]) == ([], [])


def test_empty_frontmatter_only_warns_about_recommended_keys(tmp_path):
    skill = tmp_path / "SKILL.md"
    skill.write_bytes(b"---\n---")

    findings, _ = lint_paths([skill])
    assert [(f.code, f.severity) for f in findings] == [("DPL004", "warning"), ("DPL004", "warning")]


@pytest.mark.parametrize("opener", ["---", "\ufeff---"])
def test_unclosed_frontmatter_is_an_error(tmp_path, opener):
    skill = tmp_path / "SKILL.md"
    skill.write_text(f"{opener}\nname: demo\n  ---\n", encoding="utf-8")

    findings, _ = lint_paths([skill])
    assert [f.code for f in findings if f.code == "DPL002"] == ["DPL002"]


@pytest.mark.parametrize("name", [".mcp.json", "plugin.json", "hooks.json"])
def test_reports_json_syntax_errors_for_recognized_filenames(tmp_path, name):
    config = tmp_path / name
    original = b'{\n  "broken": ,\n}\n'
    config.write_bytes(original)

    findings, fixed = lint_paths([config], apply_fix=True)
    finding, = findings
    assert (finding.code, finding.line, finding.severity, finding.fixable) == ("DPL006", 2, "error", False)
    assert fixed == []
    assert config.read_bytes() == original


def test_rejects_non_json_number_literals(tmp_path):
    config = tmp_path / "plugin.json"
    config.write_text('{"value": NaN}', encoding="utf-8")

    findings, _ = lint_paths([config])
    assert [f.code for f in findings] == ["DPL006"]


def test_fix_json_reports_only_remaining_findings_and_modified_files(tmp_path, capsys):
    skill = tmp_path / "SKILL.md"
    skill.write_text("\ufeff---\nname: demo\ndescription: Foo: bar\n---\n", encoding="utf-8")
    config = tmp_path / "plugin.json"
    config.write_text("{", encoding="utf-8")

    assert main([str(skill), "--fix", str(config), "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["error_count"] == 1
    assert result["scanned_files"] == 2
    assert result["fixed_files"] == [str(skill)]
    assert [f["code"] for f in result["findings"]] == ["DPL006"]
    assert main([str(skill), "--fix", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "findings": [], "error_count": 0, "fixed_files": [], "scanned_files": 1,
    }


def test_successful_fix_reports_no_remaining_errors_in_text(tmp_path, capsys):
    skill = tmp_path / "SKILL.md"
    skill.write_text("\ufeffA skill body.\n", encoding="utf-8")

    assert main(["--fix", str(skill)]) == 0
    output = capsys.readouterr().out
    assert "OK: no Devin CLI plugin compatibility issues found." in output
    assert "DPL001" not in output
    assert f"Auto-fixed 1 file(s): {skill}" in output


def test_package_module_cli():
    result = subprocess.run([sys.executable, "-m", "devin_plugin_lint", "--help"], capture_output=True, text=True)

    assert result.returncode == 0
    assert "usage: devin-plugin-lint" in result.stdout
    assert "--fix" in result.stdout


def test_empty_scan_reports_zero_target_files(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "README.md").write_text("Not a directory-scan target.", encoding="utf-8")

    assert main([]) == 0
    assert capsys.readouterr().out == "OK: 0 target files scanned.\n"
    assert main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "findings": [], "error_count": 0, "fixed_files": [], "scanned_files": 0,
    }


@pytest.mark.parametrize(
    "line",
    [
        "argument-hint: [file] [flags]",
        "description: [WIP] Review code",
        "description: {draft} Review code",
        "description: [review]",
        "description: `code` helper",
        "description: @team helper",
        "description: **Bold** helper",
        "description: - item",
        "description: | helper",
        "description : Helper: runs",
    ],
)
def test_quotes_values_devin_cli_cannot_read(tmp_path, line):
    skill = tmp_path / "SKILL.md"
    skill.write_text(f"---\nname: demo\n{line}\n---\n", encoding="utf-8")

    findings, _ = lint_paths([skill])
    assert [(f.code, f.line, f.fixable) for f in findings if f.code == "DPL003"] == [("DPL003", 3, True)]
    assert main(["--fix", str(skill)]) == 0
    key, _, value = line.partition(":")
    assert f"{key}: {json.dumps(value.strip())}\n" in skill.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "body",
    [
        'description: "Review" the code',
        "description: 'don't stop'",
        'description: "never closed',
        "description: d\nmeta: [a,",
        "description: Use this: when\n  the thing continues",
        "description: a: b\n\n  more",
        "description: `code` helper\n  continued",
        "description: starts here\n  then: more",
        "description:\n  - a",
        "description:\n- a",
        "description:\n  nested: value",
        "description: [WIP] Review\n  more text",
        "description: [review]\n\n  more text",
    ],
)
def test_errors_that_need_a_manual_fix_leave_the_file_alone(tmp_path, body):
    skill = tmp_path / "SKILL.md"
    original = f"---\nname: demo\n{body}\n---\n".encode("utf-8")
    skill.write_bytes(original)

    findings, fixed = lint_paths([skill], apply_fix=True)
    assert [(f.code, f.fixable) for f in findings] == [("DPL003", False)]
    assert fixed == []
    assert skill.read_bytes() == original


@pytest.mark.parametrize(
    "body",
    [
        'description: "starts here\nnote: see: this"',
        "description: 'it''s here\nnote: see: this' # ok: then",
        "description: d\nmeta: [a,\n  b]",
        "description: d\nargument-hint: [file]",
        'description: d\nallowed-tools: [Read, "Bash(a: ]b)"] # note: x',
        "description: |\n  Use: this",
        "description: >-\n  Use: this",
        "description:\n  A plain value on the next line",
        "description: &anchor hello",
        "description: !tag: x",
        "description: starts here\n  # comment: ignored",
        "description: d\nmetadata:\n  key: value",
    ],
)
def test_accepts_values_devin_cli_loads(tmp_path, body):
    skill = tmp_path / "SKILL.md"
    original = f"---\nname: demo\n{body}\n---\n".encode("utf-8")
    skill.write_bytes(original)

    assert lint_paths([skill], apply_fix=True) == ([], [])
    assert skill.read_bytes() == original


def test_checks_frontmatter_after_leading_blank_lines(tmp_path):
    skill = tmp_path / "SKILL.md"
    skill.write_text("\n  \n---\nname: demo\ndescription: Foo: bar\n---\n", encoding="utf-8")

    findings, _ = lint_paths([skill])
    assert [(f.code, f.line) for f in findings] == [("DPL003", 5)]
    assert main(["--fix", str(skill)]) == 0
    assert skill.read_text(encoding="utf-8") == '\n  \n---\nname: demo\ndescription: "Foo: bar"\n---\n'


@pytest.mark.parametrize(
    "body",
    [
        'description:\n  "starts here\nnote: see: this"',
        'description: d\nmeta:\n  "starts here\nnote: see: this"',
        'description: d\nmeta:\n  key: "starts here\nnote: see: this"',
        'description: d\nmeta:\n  - "starts here\nnote: see: this"',
    ],
)
def test_fix_leaves_quoted_values_opened_on_indented_lines_alone(tmp_path, body):
    skill = tmp_path / "SKILL.md"
    original = f"---\nname: demo\n{body}\n---\n".encode("utf-8")
    skill.write_bytes(original)

    assert lint_paths([skill], apply_fix=True) == ([], [])
    assert skill.read_bytes() == original


def test_quote_inside_block_scalar_does_not_hide_later_errors(tmp_path):
    skill = tmp_path / "SKILL.md"
    skill.write_text('---\nname: demo\ndescription: |\n  "open\nother: a: b\nlast: x"\n---\n', encoding="utf-8")

    findings, _ = lint_paths([skill])
    assert [(f.code, f.line) for f in findings] == [("DPL003", 5)]


@pytest.mark.parametrize(
    "value, comment",
    [('[a, "issue #12"] here', ""), ('["fix #12"]', ""), ("{'a #b': 1}", "  # note"), ("[WIP] Fix", " # 12")],
)
def test_fix_keeps_hashes_inside_quoted_items(tmp_path, value, comment):
    skill = tmp_path / "SKILL.md"
    skill.write_text(f"---\nname: demo\ndescription: {value}{comment}\n---\n", encoding="utf-8")

    assert main(["--fix", str(skill)]) == 0
    assert f"description: {json.dumps(value)}{comment}\n" in skill.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "body",
    [
        'description: hello\n  "quoted\nother: a: b\nlast: x"',
        'description:\n  hello\n  "quoted\nother: a: b\nlast: x"',
        'description: d\nmeta:\n  k: |\n    "open\nother: a: b\nlast: x"',
        'description: d\nmeta:\n  k: hello\n    "open\nother: a: b\nlast: x"',
        'description: d\nmeta:\n  - >-\n    "open\nother: a: b\nlast: x"',
    ],
)
def test_quote_inside_scalar_text_does_not_hide_later_errors(tmp_path, body):
    skill = tmp_path / "SKILL.md"
    skill.write_text(f"---\nname: demo\n{body}\n---\n", encoding="utf-8")

    findings, _ = lint_paths([skill])
    lines = body.split("\n")
    assert ("DPL003", lines.index("other: a: b") + 3) in [(f.code, f.line) for f in findings]


@pytest.mark.parametrize("comment", ["", "  # note"])
def test_fix_keeps_a_trailing_nonbreaking_space_inside_the_quotes(tmp_path, comment):
    skill = tmp_path / "SKILL.md"
    value = "[WIP] Review\u00a0"
    skill.write_text(f"---\nname: demo\ndescription: {value}{comment}\n---\n", encoding="utf-8")

    assert main(["--fix", str(skill)]) == 0
    quoted = json.dumps(value, ensure_ascii=False)
    assert f"description: {quoted}{comment}\n" in skill.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "body",
    [
        'meta: &a\n  "open\nx: y: z"',
        'meta: !!str\n  "open\nx: y: z"',
        'meta:\n  -\n    "open\nx: y: z"',
        'meta: &a "open\nx: y: z"',
        'meta:\n  k: &a "open\nx: y: z"',
        'meta:\n  - - "open\nx: y: z"',
        'meta:\n  "k": "open\nx: y: z"',
        '"meta": "open\nx: y: z"',
        'my key: "open\nx: y: z"',
    ],
)
def test_fix_leaves_quoted_values_after_other_openers_alone(tmp_path, body):
    skill = tmp_path / "SKILL.md"
    content = f"---\nname: demo\n{body}\n---\n"
    skill.write_text(content, encoding="utf-8")

    assert main(["--fix", str(skill)]) == 0
    assert skill.read_text(encoding="utf-8") == content
