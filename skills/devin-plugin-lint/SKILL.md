---
name: devin-plugin-lint
description: "Check plugins and SKILL.md files for common Devin CLI compatibility issues and optionally fix simple skill formatting."
---

# devin-plugin-lint

Run the read-only scan first when reviewing a plugin or writing a cross-harness skill:

```bash
devin-plugin-lint .
devin-plugin-lint --json .
```

If the package is installed in the current Python environment, `python -m devin_plugin_lint` is equivalent. A directory scan checks `SKILL.md` (case-insensitive), `.mcp.json`, `plugin.json`, and `hooks.json`. It skips symlinks and common build and dependency directories. Explicit symlinks are rejected.

## Checks

- **DPL000**: Cannot access, read as UTF-8, or fix a path safely.
- **DPL001**: Leading UTF-8 BOM in a skill.
- **DPL002**: Malformed frontmatter delimiters; body-only skills are allowed.
- **DPL003**: A frontmatter value YAML cannot read as intended, such as an unquoted `: `, `[file] [flags]`, a leading backtick or `**`, or an unclosed quote.
- **DPL004**: Warns when existing frontmatter lacks a recommended `name` or `description`.
- **DPL005**: Warns about Claude plugin root references. Check the context: hooks and braced references in Claude-layout MCP configs are supported; other contexts may leave them unset. Do not rewrite them blindly.
- **DPL006**: Invalid JSON in a recognized config file.

Use `devin-plugin-lint --fix .` to fix DPL001 and the single-line cases of DPL003; fix findings marked `MANUAL` by hand. Fixes are atomic and preserve line endings and trailing inline comments; root references and files that cannot be decoded are left unchanged. Review the files listed as modified. Exit `0` means no remaining errors (warnings or an empty scan are allowed), `1` means errors remain, and `2` means invalid CLI arguments. JSON reports `findings`, `error_count`, `fixed_files`, and `scanned_files`.
