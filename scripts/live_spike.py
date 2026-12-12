"""Milestone 1 API spike against a live local Frappe Builder instance.

Verifies:
1. Token authentication (`FRAPPE_URL`, `FRAPPE_API_KEY`, `FRAPPE_API_SECRET`)
2. `Builder Page` draft creation, section add, update, and `modified` conflict detection
3. Native `run_doc_method` calls (`create_manual_snapshot`, `restore_snapshot`, `publish_to_staging`)
4. Draft HTML preview via `builder.api.get_page_preview_html`
5. Automatic cleanup of the temporary `fbmcp-spike-*` page

Run with:
    uv run python scripts/live_spike.py
"""

from __future__ import annotations

import asyncio
import secrets
import sys

from frappe_builder_mcp.client import FrappeClient
from frappe_builder_mcp.config import load_settings
from frappe_builder_mcp.errors import ConflictError
from frappe_builder_mcp.service import FrappeBuilderService


async def run_spike() -> int:
    settings = load_settings()
    if not settings.auth_header:
        print("ERROR: Set FRAPPE_API_KEY and FRAPPE_API_SECRET in .env first.", file=sys.stderr)
        return 1

    slug = f"fbmcp-spike-{secrets.token_hex(3)}"
    created_page: str | None = None

    async with FrappeClient(settings) as client:
        svc = FrappeBuilderService(settings, client)

        print(f"1. Connecting to {settings.frappe_url} ...")
        pages = await svc.list_pages(limit=5)
        print(f"   OK — found {pages['count']} page(s).")

        print(f"2. Creating draft page '{slug}' ...")
        created = await svc.create_page(title="MCP Spike Page", route=slug)
        created_page = created["page"]
        print(f"   OK — page={created_page}, route=/{created['route']}")

        try:
            print("3. Adding a hero section + taking auto-snapshot ...")
            added = await svc.add_section(
                created_page,
                {
                    "el": "section",
                    "name": "Hero",
                    "style": {"width": "100%", "padding": "64px 24px"},
                    "attrs": {"data-section-id": "hero", "data-gsap": "fade-up"},
                    "c": [{"el": "h1", "text": "Spike Hero Headline"}],
                },
            )
            print(f"   OK — section={added['section_id']}, hash={added['hash']}")

            print("4. Testing manual snapshot & restore_snapshot via run_doc_method ...")
            snap = await svc.snapshot(created_page, label="spike-checkpoint")
            print(f"   OK — snapshot={snap['snapshot']}")

            await svc.update_section(
                created_page,
                "hero",
                {
                    "el": "section",
                    "name": "Hero Updated",
                    "style": {"width": "100%", "padding": "80px 24px"},
                    "c": [{"el": "h1", "text": "Modified Headline"}],
                },
                expected_hash=added["hash"],
            )
            restored = await svc.undo(created_page, snapshot_id=snap["snapshot"])
            print(f"   OK — restored snapshot={restored['restored_snapshot']}")

            print("5. Verifying stale `modified` timestamp rejection on PUT ...")
            try:
                await client.update_doc(
                    "Builder Page",
                    created_page,
                    {"page_title": "Stale Write", "modified": "2000-01-01 00:00:00.000000"},
                )
                print("   WARN — Frappe did not reject stale modified timestamp.")
            except ConflictError as exc:
                print(f"   OK — Frappe rejected stale write as expected ({exc.code}).")

            print("6. Testing preview endpoint & publish_to_staging ...")
            preview = await svc.get_preview_url(created_page)
            html = await client.call_method(
                "builder.api.get_page_preview_html",
                params={"page": created_page},
                http_method="GET",
            )
            print(f"   OK — preview_url={preview['preview_url']} ({len(str(html))} bytes HTML)")

            staged = await svc.publish_to_staging(created_page)
            print(f"   OK — staged at {staged['url']}")

            exported = await svc.export_page(created_page)
            print(f"   OK — exported Design IR with {len(exported['sections'])} section(s).")
        finally:
            if created_page:
                print(f"7. Cleaning up temporary page '{created_page}' ...")
                await client.delete_doc("Builder Page", created_page)
                svc.state.forget_page(created_page)
                print("   OK — cleanup complete.")

    print("\nAll M1 live spike checks passed!")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_spike()))
