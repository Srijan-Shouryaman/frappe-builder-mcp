"""Opt-in integration tests against a live local Frappe Builder instance.

Enable with:
    FBMCP_LIVE=1 uv run pytest tests/integration
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets

import pytest

from frappe_builder_mcp.client import FrappeClient
from frappe_builder_mcp.config import load_settings
from frappe_builder_mcp.errors import ConflictError, FBMcpError
from frappe_builder_mcp.gsap import gsap_script_name_for_page
from frappe_builder_mcp.service import FrappeBuilderService

pytestmark = pytest.mark.skipif(
    os.getenv("FBMCP_LIVE") != "1",
    reason="Set FBMCP_LIVE=1 with a running Frappe Builder site in .env to run live tests.",
)


def test_live_create_section_snapshot_undo_and_cleanup():
    async def _run():
        settings = load_settings()
        slug = f"fbmcp-test-{secrets.token_hex(4)}"
        async with FrappeClient(settings) as client:
            svc = FrappeBuilderService(settings, client)
            created = await svc.create_page(title="Live Integration Test", route=slug)
            page = created["page"]
            try:
                added = await svc.add_section(
                    page,
                    {
                        "el": "section",
                        "name": "Hero",
                        "attrs": {"data-section-id": "hero", "data-gsap": "fade-up"},
                        "c": [{"el": "h1", "text": "Hello Live Frappe"}],
                    },
                )
                assert added["section_id"] == "hero"

                snap = await svc.snapshot(page, label="live-test")
                assert snap["snapshot"]

                exported = await svc.export_page(page)
                assert len(exported["sections"]) == 1
            finally:
                await client.delete_doc("Builder Page", page)
                svc.state.forget_page(page)

    asyncio.run(_run())


def test_live_tokens_gsap_sync_patch_and_conflict_detection():
    async def _run():
        settings = load_settings()
        suffix = secrets.token_hex(3)
        slug = f"fbmcp-m45-{suffix}"
        ns = f"fbmcp-{suffix}-"
        created_token_names: list[str] = []
        created_page: str | None = None
        script_name: str | None = None

        async with FrappeClient(settings) as client:
            svc = FrappeBuilderService(settings, client)
            try:
                # 1. Create namespaced shadcn theme tokens & verify idempotent upsert
                tok_res = await svc.set_theme_tokens(
                    {
                        "--primary": {"value": "#111827", "dark": "#f9fafb"},
                        "radius": "0.75rem",
                    },
                    namespace=ns,
                    group=f"fbmcp-test-{suffix}",
                )
                created_token_names = [c["name"] for c in tok_res["changes"]]
                primary_tok = next(
                    c for c in tok_res["changes"] if c["token_name"] == f"{ns}primary"
                )

                # Second upsert must UPDATE existing UUIDs rather than creating duplicates
                tok_update = await svc.set_theme_tokens(
                    {"--primary": {"value": "#0f172a", "dark": "#f8fafc"}},
                    namespace=ns,
                    group=f"fbmcp-test-{suffix}",
                )
                assert tok_update["changes"][0]["action"] == "update"
                assert tok_update["changes"][0]["name"] == primary_tok["name"]

                fetched = await svc.get_theme_tokens(group=f"fbmcp-test-{suffix}")
                fetched_logical = {t["token_name"] for t in fetched["tokens"]}
                assert f"{ns}primary" in fetched_logical
                assert f"{ns}radius" in fetched_logical

                # 2. Create draft page with 2 sections using the theme tokens + GSAP effects
                created = await svc.create_page(title="Live M4+M5 Test", route=slug)
                created_page = created["page"]
                script_name = gsap_script_name_for_page(created_page)

                hero = await svc.add_section(
                    created_page,
                    {
                        "el": "section",
                        "name": "Hero",
                        "style": {
                            "width": "100%",
                            "padding": "64px 24px",
                            "color": primary_tok["css_var"],
                        },
                        "attrs": {
                            "data-section-id": "hero",
                            "data-gsap": "fade-up",
                            "data-gsap-opts": '{"y": 24, "duration": 0.6}',
                        },
                        "c": [{"el": "h1", "text": "Initial Live Hero"}],
                    },
                )
                await svc.add_section(
                    created_page,
                    {
                        "el": "section",
                        "name": "Showcase",
                        "attrs": {
                            "data-section-id": "showcase",
                            "data-gsap": "parallax-y",
                            "data-shadcn": "Card",
                        },
                        "c": [{"el": "p", "text": "Parallax block"}],
                    },
                )

                # 3. Sync GSAP -> creates real Builder Client Script + updates head_html
                synced = await svc.sync_gsap(created_page)
                assert synced["effects_bundled"] == ["fade-up", "parallax-y"]
                assert synced["client_script"] == script_name

                html = await client.call_method(
                    "builder.api.get_page_preview_html",
                    params={"page": created_page},
                    http_method="GET",
                )
                assert "gsap.min.js" in html
                assert "ScrollTrigger.min.js" in html
                assert f"--{primary_tok['name']}" in html
                assert "page_scripts" in html

                # 4. Simulate a manual UI edit directly in Frappe Builder (bypassing MCP)
                raw_doc = await client.get_doc("Builder Page", created_page)
                raw_tree = json.loads(raw_doc["draft_blocks"])
                raw_tree["children"][0]["children"][0]["innerHTML"] = "Manual UI Edit"
                await client.update_doc(
                    "Builder Page",
                    created_page,
                    {"draft_blocks": json.dumps(raw_tree), "modified": raw_doc["modified"]},
                )

                # 5. Stale update_section MUST fail with ConflictError
                with pytest.raises(ConflictError):
                    await svc.update_section(
                        created_page,
                        "hero",
                        {"el": "section", "c": [{"el": "h1", "text": "Overwrite Attempt"}]},
                        expected_hash=hero["hash"],
                    )

                # 6. pull_and_diff detects modified_by_user, then patch_block succeeds
                diff = await svc.pull_and_diff(created_page)
                assert diff["has_user_changes"] is True
                hero_diff = next(s for s in diff["sections"] if s["section_id"] == "hero")
                assert hero_diff["status"] == "modified_by_user"

                fresh_hero = await svc.get_section(created_page, "hero")
                h1_ref = fresh_hero["section"]["c"][0]["ref"]
                patched = await svc.patch_block(
                    created_page,
                    h1_ref,
                    expected_hash=fresh_hero["hash"],
                    text="Merged Live Headline",
                )
                assert patched["block"]["text"] == "Merged Live Headline"

                # 7. Move & duplicate sections live
                moved = await svc.move_section(created_page, "showcase", 0)
                assert moved["order"] == ["showcase", "hero"]
                dup = await svc.duplicate_section(created_page, "hero")
                assert dup["section_id"] == "hero-copy"
            finally:
                if created_page:
                    await client.delete_doc("Builder Page", created_page)
                    svc.state.forget_page(created_page)
                if script_name:
                    with contextlib.suppress(FBMcpError):
                        await client.delete_doc("Builder Client Script", script_name)
                for tok_name in created_token_names:
                    with contextlib.suppress(FBMcpError):
                        await client.delete_doc("Builder Token", tok_name)

    asyncio.run(_run())
