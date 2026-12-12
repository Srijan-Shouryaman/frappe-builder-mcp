"""MCP v2 stdio server exposing the Frappe Builder MCP v1 tool surface."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer

from .client import FrappeClient
from .config import Settings, load_settings
from .errors import FBMcpError
from .service import FrappeBuilderService


def _serialize(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


async def _run_tool(coro: Awaitable[Any]) -> str:
    try:
        result = await coro
        return _serialize(result)
    except FBMcpError as exc:
        return _serialize(exc.to_dict())
    except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive boundary
        return _serialize({"error": "UNEXPECTED_ERROR", "message": str(exc)})


def create_server(
    settings: Settings | None = None,
    *,
    service_factory: Callable[[Settings], FrappeBuilderService] | None = None,
) -> MCPServer[Any]:
    """Create and configure the MCPServer with all Frappe Builder tools."""
    cfg = settings or load_settings()
    active_service: list[FrappeBuilderService] = []

    @asynccontextmanager
    async def lifespan(_app: MCPServer[Any]):
        if service_factory is not None:
            svc = service_factory(cfg)
            active_service.append(svc)
            try:
                yield
            finally:
                active_service.clear()
        else:
            async with FrappeClient(cfg) as client:
                svc = FrappeBuilderService(cfg, client)
                active_service.append(svc)
                try:
                    yield
                finally:
                    active_service.clear()

    mcp = MCPServer(
        name="frappe-builder-mcp",
        instructions=(
            "Section-scoped, draft-first Frappe Builder MCP. Always call list_sections or "
            "get_section before editing, pass expected_hash on update_section/patch_block, "
            "and use pull_and_diff to detect manual edits made in the Frappe Builder UI."
        ),
        lifespan=lifespan,
    )

    def _svc() -> FrappeBuilderService:
        if not active_service:
            raise RuntimeError("Frappe Builder MCP server lifespan is not active.")
        return active_service[0]

    # ---- Pages ----

    @mcp.tool()
    async def list_pages(
        route_contains: str | None = None,
        published: bool | None = None,
        staging: bool | None = None,
        limit: int = 50,
    ) -> str:
        """List Frappe Builder pages with name, route, title, status, and modified timestamp."""
        return await _run_tool(
            _svc().list_pages(
                route_contains=route_contains,
                published=published,
                staging=staging,
                limit=limit,
            )
        )

    @mcp.tool()
    async def create_page(
        title: str,
        route: str,
        page_name: str | None = None,
        seo: dict[str, Any] | None = None,
        root_styles: dict[str, Any] | None = None,
    ) -> str:
        """Create a new draft-only Builder Page with an empty root block and optional SEO fields."""
        return await _run_tool(
            _svc().create_page(
                title=title,
                route=route,
                page_name=page_name,
                seo=seo,
                root_styles=root_styles,
            )
        )

    @mcp.tool()
    async def get_page_meta(page: str) -> str:
        """Read SEO and routing metadata for a Builder Page."""
        return await _run_tool(_svc().get_page_meta(page))

    @mcp.tool()
    async def update_page_meta(
        page: str,
        page_title: str | None = None,
        route: str | None = None,
        meta_description: str | None = None,
        canonical_url: str | None = None,
        language: str | None = None,
        disable_indexing: bool | None = None,
        authenticated_access: bool | None = None,
    ) -> str:
        """Update SEO, title, or route fields on a Builder Page."""
        return await _run_tool(
            _svc().update_page_meta(
                page,
                page_title=page_title,
                route=route,
                meta_description=meta_description,
                canonical_url=canonical_url,
                language=language,
                disable_indexing=disable_indexing,
                authenticated_access=authenticated_access,
            )
        )

    # ---- Sections ----

    @mcp.tool()
    async def list_sections(page: str) -> str:
        """Return a token-lean outline of top-level sections on a page with hashes and UI/GSAP tags."""
        return await _run_tool(_svc().list_sections(page))

    @mcp.tool()
    async def get_section(page: str, section_id: str) -> str:
        """Read one section in compact block format along with its current conflict-check hash."""
        return await _run_tool(_svc().get_section(page, section_id))

    @mcp.tool()
    async def add_section(
        page: str,
        section: dict[str, Any],
        index: int | None = None,
        section_id: str | None = None,
    ) -> str:
        """Insert a new validated section into the page draft (auto-snapshotted)."""
        return await _run_tool(
            _svc().add_section(page, section, index=index, section_id=section_id)
        )

    @mcp.tool()
    async def update_section(
        page: str,
        section_id: str,
        section: dict[str, Any],
        expected_hash: str,
    ) -> str:
        """Replace one section in the draft. Fails with CONFLICT if modified outside this turn."""
        return await _run_tool(
            _svc().update_section(page, section_id, section, expected_hash)
        )

    @mcp.tool()
    async def patch_block(
        page: str,
        ref: str,
        expected_hash: str,
        style: dict[str, Any] | None = None,
        m_style: dict[str, Any] | None = None,
        t_style: dict[str, Any] | None = None,
        attrs: dict[str, Any] | None = None,
        text: str | None = None,
        classes: list[str] | None = None,
        name: str | None = None,
    ) -> str:
        """Apply a surgical update to one block inside a section (pass the owning section's hash)."""
        return await _run_tool(
            _svc().patch_block(
                page,
                ref,
                expected_hash,
                style=style,
                m_style=m_style,
                t_style=t_style,
                attrs=attrs,
                text=text,
                classes=classes,
                name=name,
            )
        )

    @mcp.tool()
    async def move_section(page: str, section_id: str, new_index: int) -> str:
        """Reorder a top-level section to a new 0-based index in the draft."""
        return await _run_tool(_svc().move_section(page, section_id, new_index))

    @mcp.tool()
    async def remove_section(
        page: str,
        section_id: str,
        expected_hash: str | None = None,
    ) -> str:
        """Remove a top-level section from the draft (auto-snapshotted)."""
        return await _run_tool(
            _svc().remove_section(page, section_id, expected_hash=expected_hash)
        )

    @mcp.tool()
    async def duplicate_section(
        page: str,
        section_id: str,
        new_section_id: str | None = None,
        index: int | None = None,
    ) -> str:
        """Clone an existing section with fresh blockIds and a unique data-section-id."""
        return await _run_tool(
            _svc().duplicate_section(
                page, section_id, new_section_id=new_section_id, index=index
            )
        )

    # ---- Sync ----

    @mcp.tool()
    async def pull_and_diff(page: str, update_baseline: bool = True) -> str:
        """Pull live draft state and report sections modified, added, or removed manually in Builder."""
        return await _run_tool(_svc().pull_and_diff(page, update_baseline=update_baseline))

    # ---- History ----

    @mcp.tool()
    async def snapshot(page: str, label: str | None = None) -> str:
        """Create a native Frappe Builder manual snapshot of the current page draft."""
        return await _run_tool(_svc().snapshot(page, label=label))

    @mcp.tool()
    async def list_snapshots(page: str, limit: int = 20) -> str:
        """List available Builder Snapshots for a page (newest first)."""
        return await _run_tool(_svc().list_snapshots(page, limit=limit))

    @mcp.tool()
    async def undo(page: str, snapshot_id: str | None = None) -> str:
        """Restore a snapshot (latest by default) non-destructively into the page's draft."""
        return await _run_tool(_svc().undo(page, snapshot_id=snapshot_id))

    # ---- Theme Tokens ----

    @mcp.tool()
    async def get_theme_tokens(group: str | None = None) -> str:
        """Fetch Builder Tokens and render them as shadcn-compatible CSS custom properties."""
        return await _run_tool(_svc().get_theme_tokens(group=group))

    @mcp.tool()
    async def set_theme_tokens(
        tokens: dict[str, Any],
        namespace: str = "",
        group: str = "shadcn-theme",
        dry_run: bool = False,
    ) -> str:
        """Upsert shadcn CSS variables as Frappe Builder Tokens (light/dark values supported)."""
        return await _run_tool(
            _svc().set_theme_tokens(
                tokens, namespace=namespace, group=group, dry_run=dry_run
            )
        )

    # ---- GSAP Motion ----

    @mcp.tool()
    async def list_gsap_effects() -> str:
        """List available prebuilt GSAP effects and their option schemas from the local library."""
        return _serialize(_svc().list_gsap_effects())

    @mcp.tool()
    async def sync_gsap(page: str) -> str:
        """Scan [data-gsap] tags on a page and sync its GSAP CDN head_html + preview client script."""
        return await _run_tool(_svc().sync_gsap(page))

    # ---- Preview & Publishing ----

    @mcp.tool()
    async def get_preview_url(page: str, color_scheme: str | None = None) -> str:
        """Return the authenticated draft preview URL and route URL for Playwright/browser checks."""
        return await _run_tool(_svc().get_preview_url(page, color_scheme=color_scheme))

    @mcp.tool()
    async def publish_to_staging(page: str) -> str:
        """Promote draft blocks to a staging route (served for review, hidden from sitemap/SEO)."""
        return await _run_tool(_svc().publish_to_staging(page))

    @mcp.tool()
    async def publish(page: str) -> str:
        """Promote draft blocks to live production (blocked unless FBMCP_ALLOW_PUBLISH=true)."""
        return await _run_tool(_svc().publish(page))

    @mcp.tool()
    async def unpublish(page: str) -> str:
        """Take a published or staged Builder Page back to draft-only status."""
        return await _run_tool(_svc().unpublish(page))

    # ---- Export ----

    @mcp.tool()
    async def export_page(page: str) -> str:
        """Export sections, theme tokens, CSS, SEO metadata, and GSAP usages as Design IR JSON."""
        return await _run_tool(_svc().export_page(page))

    return mcp


def main() -> None:
    """CLI entry point for `frappe-builder-mcp` (stdio transport)."""
    server = create_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
