from __future__ import annotations

import json
from pathlib import Path

from devin_plugin_lint.cli import lint_paths, main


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
    assert "${DEVIN_PLUGIN_ROOT:-.}" in skill.read_text(encoding="utf-8")
    assert "${DEVIN_PLUGIN_ROOT:-.}" in mcp.read_text(encoding="utf-8")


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
