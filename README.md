# Frappe Builder MCP

Token-lean, draft-first, section-scoped **Model Context Protocol (MCP)** server for **Frappe Builder**.

Built for multi-agent frontend workflows (Planner → Designer → Reviewer → Coder) where agents read and edit pages one section at a time, never overwrite manual changes made in Frappe Builder's visual UI, preview live GSAP animations inside Frappe Builder, and export a clean Design IR for React / Next.js code generation.

## Key Capabilities

- **Section-level reads & writes** — `list_sections` returns compact outlines + content hashes; `get_section` / `update_section` / `patch_block` use Frappe Builder's compact block codec (`el`, `ref`, `style`, `m_style`, `t_style`, `attrs`, `text`, `c`).
- **Protects manual Builder UI edits** — Every section mutation checks `expected_hash` against live Frappe state and refuses with `CONFLICT` + a structural diff if you edited the section manually. Canonical hashes ignore editor-regenerated `blockId`s.
- **Draft-first & native snapshots** — All agent edits write exclusively to `draft_blocks` and trigger Frappe Builder's native `create_manual_snapshot` before every mutation. `undo` restores non-destructively into the draft.
- **Safe publishing** — Live `publish()` is disabled by default (`FBMCP_ALLOW_PUBLISH=false`); agents can promote to `publish_to_staging()` for Playwright review routes.
- **Live GSAP previews** — `sync_gsap` bundles only the `preview.js` files from `library/gsap/<effect-id>/` actually used on a page into a per-page `Builder Client Script`, wrapped in `gsap.matchMedia()` (`prefers-reduced-motion: no-preference`), and manages marker-delimited CDN tags in `head_html`.
- **shadcn/ui Theme Tokens** — `set_theme_tokens` / `get_theme_tokens` map shadcn CSS variables (`--primary`, `--background`, `--radius`, fonts, with light + dark values) directly to Frappe `Builder Token` records.

## Setup

1. Install dependencies with `uv`:
   ```powershell
   uv sync --extra dev
   ```
2. Copy `.env.example` to `.env` and fill in your local Frappe Builder URL and API credentials (Frappe Desk → **User → Settings → API Access → Generate Keys**):
   ```powershell
   Copy-Item .env.example .env
   ```
3. Run the Milestone 1 live spike script against your running Frappe site:
   ```powershell
   uv run python scripts/live_spike.py
   ```
4. Start the MCP server (stdio transport):
   ```powershell
   uv run frappe-builder-mcp
   ```

> [!TIP]
> Reload the Frappe Builder editor tab after an agent turn completes so the editor picks up the latest `draft_blocks` before making manual UI edits.

## Running Tests

Zero-token unit & contract tests (no live Frappe or LLM required):
```powershell
uv run pytest
```

Opt-in live integration tests against your `.env` Frappe site (auto-cleans `fbmcp-test-*` pages):
```powershell
$env:FBMCP_LIVE = "1"
uv run pytest tests/integration
```

## Wiring into Google Antigravity SDK

Install the optional SDK extra and set `GEMINI_API_KEY` in `.env` (get one from https://aistudio.google.com/app/api-keys):

```powershell
uv sync --extra dev --extra agent
uv run python scripts/sdk_smoke.py
```

```python
import sys
from google.antigravity import Agent, LocalAgentConfig, types
from google.antigravity.hooks import policy

frappe_mcp = types.McpStdioServer(
    name="frappe_builder",
    command=sys.executable,
    args=["-m", "frappe_builder_mcp.server"],
    disabled_tools=["publish"],
)

config = LocalAgentConfig(
    mcp_servers=[frappe_mcp],
    policies=[
        policy.deny_all(),
        policy.allow(frappe_mcp),
    ],
)

async with Agent(config) as agent:
    response = await agent.chat("List sections on my draft page and refine the hero copy.")
    print(await response.text())
```

## v1 Tool Reference

| Group | Tools |
| :--- | :--- |
| **Pages** | `list_pages`, `create_page`, `get_page_meta`, `update_page_meta` |
| **Sections** | `list_sections`, `get_section`, `add_section`, `update_section`, `patch_block`, `move_section`, `remove_section`, `duplicate_section` |
| **Sync** | `pull_and_diff` |
| **History** | `snapshot`, `list_snapshots`, `undo` |
| **Theme** | `get_theme_tokens`, `set_theme_tokens` |
| **GSAP Motion** | `list_gsap_effects`, `sync_gsap` |
| **Preview & Publish** | `get_preview_url`, `publish_to_staging`, `publish`, `unpublish` |
| **Export (Phase 2)** | `export_page` |
