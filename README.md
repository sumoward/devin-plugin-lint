# devin-plugin-lint

Lint plugin files and fix common `SKILL.md` issues for **Devin CLI** compatibility. Requires Python 3.9 or later and has no runtime dependencies.

Unofficial: not affiliated with or endorsed by Cognition.

## Install and run

```bash
pipx install devin-plugin-lint
devin-plugin-lint path/to/plugin
devin-plugin-lint --fix path/to/plugin
devin-plugin-lint path/to/plugin --json path/to/another-plugin
```

To install the latest version from GitHub instead:

```bash
pipx install git+https://github.com/sumoward/devin-plugin-lint
```

If you install the package into your Python environment (e.g. `python -m pip install .` from a clone), you can also run `python -m devin_plugin_lint`. To use the bundled Devin skill, copy [its directory](https://github.com/sumoward/devin-plugin-lint/tree/main/skills/devin-plugin-lint) into your project's `.devin/skills/` and make sure the linter is installed on the machine running the skill.

Pass files, directories, or both; the default is the current directory. Directory scans look for `SKILL.md` (case-insensitive), `.mcp.json`, `plugin.json`, and `hooks.json`. They skip symlinks and prune `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, and `build` below each requested directory. Explicit regular files are checked even if their names differ; in that case only the root-reference check applies. Explicit symlinks are rejected.

## Checks

| Code | Severity | Auto-fixable | Description |
|---|---|---|---|
| `DPL000` | error | No | Cannot access, read as UTF-8, or fix a path safely |
| `DPL001` | error | Yes | Leading UTF-8 BOM in a skill |
| `DPL002` | error | No | Malformed frontmatter delimiters; a skill without frontmatter is allowed |
| `DPL003` | error | Some | A frontmatter value YAML cannot read as intended, such as an unquoted `: `, `[file] [flags]`, a leading backtick or `**`, or an unclosed quote |
| `DPL004` | warning | No | Missing recommended `name` or `description` in existing frontmatter |
| `DPL005` | warning | No | Claude plugin root reference; review whether Devin supports it in context |
| `DPL006` | error | No | Invalid JSON in `.mcp.json`, `plugin.json`, or `hooks.json` |

Devin supports Claude plugin root references in hook commands and braced references in [Claude-layout MCP server configs](https://docs.devin.ai/cli/extensibility/plugins/overview). They may be unset elsewhere. This tool never rewrites them. It checks a small subset of YAML frontmatter and JSON syntax, not plugin schemas, runtime behavior, or overall compatibility.

## Output and fixes

- Exit **0** if there are no errors (including warnings only or no files found), **1** if any errors remain, and **2** for incorrect command-line arguments.
- `--json` emits `findings`, `error_count`, `fixed_files`, and `scanned_files` (unique target files the scan attempted to read).
- By default, no files change. `--fix` removes a skill's leading BOM and quotes single-line values without changing inline comments or line endings. Values spanning several lines and broken quotes are reported as `MANUAL` and left as they are. Fixes replace files atomically; undecodable files are left untouched.
- With `--fix`, findings and the exit status are based on a fresh scan, including any operational errors from applying fixes. The output separately lists the files changed. Review the diff before committing.
