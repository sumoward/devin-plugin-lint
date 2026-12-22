# AI Lessons Learned — `devin-plugin-lint`

- **Silent skill skips are worse than loud errors:** Across Claude Code, Codex, and Devin CLI, tiny YAML frontmatter differences (UTF-8 BOMs, unquoted `: ` inside `description:`) cause agents to silently omit skills without telling the user. A zero-dependency stdlib linter catches these in milliseconds in CI.
- **Cross-harness env vars need portable defaults:** Replacing `${CLAUDE_PLUGIN_ROOT}` with `${DEVIN_PLUGIN_ROOT:-.}` keeps scripts runnable locally and across harnesses without hardcoding paths.
- **Keep plugin linters dependency-free:** Using only Python's standard library (`re`, `json`, `argparse`, `pathlib`) means `devin-plugin-lint` runs cleanly via `pipx` or `python -m` on Windows, Linux, WSL, and macOS with zero PyYAML install friction.
