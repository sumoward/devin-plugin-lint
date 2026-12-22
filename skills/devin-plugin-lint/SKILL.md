---
name: devin-plugin-lint
description: "Lint and auto-migrate Claude Code plugins and SKILL.md files so Devin CLI does not silently skip them."
---

# devin-plugin-lint

Run `devin-plugin-lint` whenever porting a Claude Code plugin or authoring a cross-harness `SKILL.md` for Devin CLI:

```bash
devin-plugin-lint .
devin-plugin-lint --fix .
devin-plugin-lint --json .
```

## Checks
- **DPL001**: Strips leading UTF-8 BOM before `---` frontmatter.
- **DPL002**: Flags missing or malformed YAML frontmatter delimiters.
- **DPL003**: Quotes unquoted `: ` sequences in YAML frontmatter scalar values (which cause Devin CLI to silently skip skills).
- **DPL004**: Warns when `name` or `description` is missing.
- **DPL005**: Flags and rewrites Claude plugin root env var references (`CLAUDE_PLUGIN_ROOT`, unset in Devin CLI) to `${DEVIN_PLUGIN_ROOT:-.}`.
