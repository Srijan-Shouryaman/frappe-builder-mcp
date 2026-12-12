"""Tests verifying FastMCP tool registration and JSON error serialization."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from frappe_builder_mcp.client import FrappeClient
from frappe_builder_mcp.config import Settings
from frappe_builder_mcp.server import create_server
from frappe_builder_mcp.service import FrappeBuilderService
from tests.contract.test_mcp_flows import FakeFrappeServer

SEED_LIBRARY_DIR = Path(__file__).resolve().parents[2] / "library" / "gsap"

EXPECTED_TOOLS = {
    "list_pages",
    "create_page",
    "get_page_meta",
    "update_page_meta",
    "list_sections",
    "get_section",
    "add_section",
    "update_section",
    "patch_block",
    "move_section",
    "remove_section",
    "duplicate_section",
    "pull_and_diff",
    "snapshot",
    "list_snapshots",
    "undo",
    "get_theme_tokens",
    "set_theme_tokens",
    "list_gsap_effects",
    "sync_gsap",
    "get_preview_url",
    "publish_to_staging",
    "publish",
    "unpublish",
    "export_page",
}


def test_fastmcp_registers_all_v1_tools_and_executes_via_tool_layer(tmp_path: Path):
    async def _run():
        fake = FakeFrappeServer()
        settings = Settings(
            FRAPPE_URL="http://frappe.test",
            FRAPPE_API_KEY="key",
            FRAPPE_API_SECRET="secret",
            FBMCP_ALLOW_PUBLISH=False,
            GSAP_LIBRARY_DIR=SEED_LIBRARY_DIR,
            FBMCP_STATE_DIR=tmp_path / ".fbmcp",
        )
        client = FrappeClient(settings, transport=fake.transport())
        svc = FrappeBuilderService(settings, client)

        mcp = create_server(settings, service_factory=lambda _cfg: svc)
        tools = await mcp.list_tools()
        names = {t.name for t in tools}
        assert EXPECTED_TOOLS == names

        # Invoke tools through MCPServer lifespan context
        assert mcp.settings.lifespan is not None
        async with mcp.settings.lifespan(mcp):
            res_fx = await mcp.call_tool("list_gsap_effects", {})
            fx_payload = json.loads(res_fx.content[0].text)
            assert fx_payload["count"] >= 2

            res_create = await mcp.call_tool(
                "create_page", {"title": "MCP Smoke", "route": "mcp-smoke"}
            )
            created = json.loads(res_create.content[0].text)
            page = created["page"]

            # Live publish must return structured PUBLISH_DISABLED JSON error
            res_pub = await mcp.call_tool("publish", {"page": page})
            pub_payload = json.loads(res_pub.content[0].text)
            assert pub_payload["error"] == "PUBLISH_DISABLED"

        await client.aclose()

    asyncio.run(_run())
