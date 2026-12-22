# devin-plugin-lint

Pure-stdlib Python CLI and Devin skill that lints and auto-migrates Claude Code plugins and `SKILL.md` files for **Devin CLI** compatibility.

## Why?

Teams porting Claude Code plugins to Devin CLI frequently hit silent skill skips caused by:
1. **Strict YAML frontmatter parsing** — unquoted `: ` inside `description:` (e.g., `description: Helper: runs checks`) causes Devin CLI to silently drop the skill.
2. **UTF-8 BOM before `---`** — breaks strict frontmatter parsers.
3. **Unset `${CLAUDE_PLUGIN_ROOT}`** — references in `SKILL.md`, `hooks.json`, or `.mcp.json` resolve empty under Devin CLI.

## Install & Run

```bash
pipx install git+https://github.com/sumoward/devin-plugin-lint
devin-plugin-lint path/to/plugin
devin-plugin-lint --fix path/to/plugin
devin-plugin-lint --json path/to/plugin
```

## Checks

| Code | Severity | Auto-fixable | Description |
|---|---|---|---|
| `DPL001` | error | Yes | Leading UTF-8 BOM before `---` |
| `DPL002` | error | No | Missing or malformed YAML frontmatter delimiters |
| `DPL003` | error | Yes | Unquoted `: ` in YAML frontmatter value |
| `DPL004` | warning | No | Missing recommended `name` or `description` key |
| `DPL005` | error | Yes | `${CLAUDE_PLUGIN_ROOT}` / `$CLAUDE_PLUGIN_ROOT` reference |
