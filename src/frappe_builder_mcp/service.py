"""High-level orchestration layer implementing all Frappe Builder MCP capabilities."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from .client import FrappeClient
from .codec import make_empty_root
from .config import Settings
from .errors import NotFoundError, PublishDisabledError, ValidationError
from .gsap import (
    GsapLibrary,
    build_gsap_preview_bundle,
    gsap_script_name_for_page,
    upsert_gsap_head_html,
)
from .ir import DesignPageIR, DesignSectionIR, GsapEffectUsageIR, PageSeoIR, ThemeTokenIR
from .sections import (
    PageTree,
    add_section_to_tree,
    collect_page_gsap_usages,
    collect_section_metadata,
    compute_section_hash,
    duplicate_section_in_tree,
    find_block_in_tree,
    find_section,
    get_section_id,
    list_section_outlines,
    move_section_in_tree,
    parse_page_tree,
    patch_block_fields,
    remove_section_from_tree,
    replace_section_in_tree,
    section_to_compact,
)
from .sync import SyncStateStore, assert_section_hash_matches, diff_page_against_state
from .tokens import normalize_token_spec, tokens_to_css
from .validate import assert_valid_block_tree

PAGE_DOCTYPE = "Builder Page"
SNAPSHOT_DOCTYPE = "Builder Snapshot"
TOKEN_DOCTYPE = "Builder Token"
SCRIPT_DOCTYPE = "Builder Client Script"

PAGE_META_FIELDS: tuple[str, ...] = (
    "page_title",
    "meta_description",
    "canonical_url",
    "language",
    "route",
    "disable_indexing",
    "authenticated_access",
)


class FrappeBuilderService:
    """Domain service backing every Frappe Builder MCP tool."""

    def __init__(
        self,
        settings: Settings,
        client: FrappeClient,
        *,
        state_store: SyncStateStore | None = None,
        gsap_library: GsapLibrary | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.state = state_store or SyncStateStore(settings.state_file)
        self.gsap = gsap_library or GsapLibrary(settings.gsap_library_dir)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get_page_and_tree(self, page: str) -> tuple[dict[str, Any], PageTree]:
        doc = await self.client.get_doc(PAGE_DOCTYPE, page)
        raw = doc.get("draft_blocks") or doc.get("blocks")
        tree = parse_page_tree(raw)
        return doc, tree

    async def _maybe_auto_snapshot(self, page: str, doc: dict[str, Any], label: str) -> str | None:
        if not self.settings.auto_snapshot:
            return None
        if not (doc.get("draft_blocks") or doc.get("blocks")):
            return None
        return await self.client.run_doc_method(
            PAGE_DOCTYPE,
            page,
            "create_manual_snapshot",
            {"label": label},
        )

    async def _save_draft_tree(
        self,
        page: str,
        tree: PageTree,
        *,
        modified: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"draft_blocks": tree.serialize()}
        if modified:
            payload["modified"] = modified
        updated = await self.client.update_doc(PAGE_DOCTYPE, page, payload)
        self.state.record_page_snapshot(page, tree, modified=updated.get("modified"))
        return updated

    def _validate_section(self, section_block: dict[str, Any]) -> None:
        known = self.gsap.known_ids()
        assert_valid_block_tree(
            section_block,
            known_gsap_effects=known if known else None,
            max_bytes=self.settings.max_section_bytes,
        )

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------

    async def list_pages(
        self,
        *,
        route_contains: str | None = None,
        published: bool | None = None,
        staging: bool | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        filters: list[list[Any]] = []
        if route_contains:
            filters.append(["route", "like", f"%{route_contains}%"])
        if published is not None:
            filters.append(["published", "=", 1 if published else 0])
        if staging is not None:
            filters.append(["staging", "=", 1 if staging else 0])

        rows = await self.client.list_docs(
            PAGE_DOCTYPE,
            fields=["name", "page_title", "route", "published", "staging", "modified"],
            filters=filters or None,
            order_by="modified desc",
            limit=limit,
        )
        return {"pages": rows, "count": len(rows)}

    async def create_page(
        self,
        title: str,
        route: str,
        *,
        page_name: str | None = None,
        seo: dict[str, Any] | None = None,
        root_styles: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_route = route.strip().strip("/")
        if not clean_route:
            raise ValidationError("route cannot be empty.")

        empty_tree = PageTree(root=make_empty_root(root_styles), as_list=False)
        payload: dict[str, Any] = {
            "page_title": title.strip() or "Untitled Page",
            "route": clean_route,
            "published": 0,
            "staging": 0,
            "blocks": "[]",
            "draft_blocks": empty_tree.serialize(),
        }
        if page_name:
            payload["page_name"] = page_name.strip()
        if seo:
            for key in ("meta_description", "canonical_url", "language", "disable_indexing"):
                if key in seo and seo[key] is not None:
                    payload[key] = seo[key]

        created = await self.client.create_doc(PAGE_DOCTYPE, payload)
        name = str(created.get("name") or created.get("page_name") or "")
        self.state.record_page_snapshot(name, empty_tree, modified=created.get("modified"))
        return {
            "page": name,
            "route": created.get("route"),
            "page_title": created.get("page_title"),
            "published": bool(created.get("published")),
            "staging": bool(created.get("staging")),
            "modified": created.get("modified"),
        }

    async def get_page_meta(self, page: str) -> dict[str, Any]:
        doc = await self.client.get_doc(PAGE_DOCTYPE, page)
        return {
            "page": doc.get("name", page),
            "page_title": doc.get("page_title"),
            "route": doc.get("route"),
            "published": bool(doc.get("published")),
            "staging": bool(doc.get("staging")),
            "meta_description": doc.get("meta_description"),
            "canonical_url": doc.get("canonical_url"),
            "language": doc.get("language"),
            "disable_indexing": bool(doc.get("disable_indexing")),
            "authenticated_access": bool(doc.get("authenticated_access")),
            "modified": doc.get("modified"),
        }

    async def update_page_meta(
        self,
        page: str,
        *,
        page_title: str | None = None,
        route: str | None = None,
        meta_description: str | None = None,
        canonical_url: str | None = None,
        language: str | None = None,
        disable_indexing: bool | None = None,
        authenticated_access: bool | None = None,
    ) -> dict[str, Any]:
        doc = await self.client.get_doc(PAGE_DOCTYPE, page)
        updates: dict[str, Any] = {}
        candidate = {
            "page_title": page_title,
            "route": route.strip().strip("/") if isinstance(route, str) else None,
            "meta_description": meta_description,
            "canonical_url": canonical_url,
            "language": language,
            "disable_indexing": (1 if disable_indexing else 0) if disable_indexing is not None else None,
            "authenticated_access": (
                (1 if authenticated_access else 0) if authenticated_access is not None else None
            ),
        }
        for key, val in candidate.items():
            if val is not None:
                updates[key] = val
        if not updates:
            raise ValidationError("Provide at least one metadata field to update.")
        if doc.get("modified"):
            updates["modified"] = doc["modified"]

        updated = await self.client.update_doc(PAGE_DOCTYPE, page, updates)
        return {
            "page": updated.get("name", page),
            "updated_fields": sorted(k for k in updates if k != "modified"),
            "modified": updated.get("modified"),
        }

    # ------------------------------------------------------------------
    # Sections (token-lean reads & conflict-safe draft writes)
    # ------------------------------------------------------------------

    async def list_sections(self, page: str) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        outlines = list_section_outlines(tree)
        self.state.record_page_snapshot(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "route": doc.get("route"),
            "modified": doc.get("modified"),
            "using_draft": bool(doc.get("draft_blocks")),
            "sections": outlines,
        }

    async def get_section(self, page: str, section_id: str) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        idx, section = find_section(tree, section_id)
        self.state.record_section(page, section, modified=doc.get("modified"))
        meta = collect_section_metadata(section)
        return {
            "page": page,
            "index": idx,
            "section_id": meta["section_id"],
            "hash": meta["hash"],
            "shadcn": meta["shadcn"],
            "gsap": meta["gsap"],
            "block_count": meta["block_count"],
            "modified": doc.get("modified"),
            "section": section_to_compact(section),
        }

    async def add_section(
        self,
        page: str,
        section: dict[str, Any],
        *,
        index: int | None = None,
        section_id: str | None = None,
    ) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        assigned_id, expanded = add_section_to_tree(
            tree, section, index=index, section_id=section_id
        )
        self._validate_section(expanded)
        snap = await self._maybe_auto_snapshot(page, doc, f"fbmcp:add_section:{assigned_id}")
        updated = await self._save_draft_tree(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "section_id": assigned_id,
            "hash": compute_section_hash(expanded),
            "snapshot": snap,
            "modified": updated.get("modified"),
            "section": section_to_compact(expanded),
        }

    async def update_section(
        self,
        page: str,
        section_id: str,
        section: dict[str, Any],
        expected_hash: str,
    ) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        _, current = find_section(tree, section_id)
        assert_section_hash_matches(page, current, expected_hash, self.state)

        new_id, expanded = replace_section_in_tree(tree, section_id, section)
        self._validate_section(expanded)
        snap = await self._maybe_auto_snapshot(page, doc, f"fbmcp:update_section:{new_id}")
        updated = await self._save_draft_tree(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "section_id": new_id,
            "previous_hash": expected_hash,
            "hash": compute_section_hash(expanded),
            "snapshot": snap,
            "modified": updated.get("modified"),
            "section": section_to_compact(expanded),
        }

    async def patch_block(
        self,
        page: str,
        ref: str,
        expected_hash: str,
        *,
        style: dict[str, Any] | None = None,
        m_style: dict[str, Any] | None = None,
        t_style: dict[str, Any] | None = None,
        attrs: dict[str, Any] | None = None,
        text: str | None = None,
        classes: list[str] | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        owner_section, block = find_block_in_tree(tree, ref)
        if owner_section is None:
            raise ValidationError(
                "Cannot patch the page root via patch_block; target a block inside a section."
            )

        assert_section_hash_matches(page, owner_section, expected_hash, self.state)
        patch_block_fields(
            block,
            style=style,
            m_style=m_style,
            t_style=t_style,
            attrs=attrs,
            text=text,
            classes=classes,
            name=name,
        )
        self._validate_section(owner_section)

        sec_id = get_section_id(owner_section)
        snap = await self._maybe_auto_snapshot(page, doc, f"fbmcp:patch_block:{sec_id}")
        updated = await self._save_draft_tree(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "section_id": sec_id,
            "ref": ref,
            "previous_hash": expected_hash,
            "hash": compute_section_hash(owner_section),
            "snapshot": snap,
            "modified": updated.get("modified"),
            "block": section_to_compact(block),
        }

    async def move_section(self, page: str, section_id: str, new_index: int) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        final_idx = move_section_in_tree(tree, section_id, new_index)
        snap = await self._maybe_auto_snapshot(page, doc, f"fbmcp:move_section:{section_id}")
        updated = await self._save_draft_tree(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "section_id": section_id,
            "new_index": final_idx,
            "order": [get_section_id(c) for c in tree.root.get("children") or []],
            "snapshot": snap,
            "modified": updated.get("modified"),
        }

    async def remove_section(
        self,
        page: str,
        section_id: str,
        *,
        expected_hash: str | None = None,
    ) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        _, current = find_section(tree, section_id)
        if expected_hash is not None:
            assert_section_hash_matches(page, current, expected_hash, self.state)

        remove_section_from_tree(tree, section_id)
        snap = await self._maybe_auto_snapshot(page, doc, f"fbmcp:remove_section:{section_id}")
        updated = await self._save_draft_tree(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "removed_section_id": section_id,
            "remaining_order": [get_section_id(c) for c in tree.root.get("children") or []],
            "snapshot": snap,
            "modified": updated.get("modified"),
        }

    async def duplicate_section(
        self,
        page: str,
        section_id: str,
        *,
        new_section_id: str | None = None,
        index: int | None = None,
    ) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        assigned_id, cloned = duplicate_section_in_tree(
            tree, section_id, new_section_id=new_section_id, index=index
        )
        snap = await self._maybe_auto_snapshot(page, doc, f"fbmcp:duplicate_section:{assigned_id}")
        updated = await self._save_draft_tree(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "source_section_id": section_id,
            "section_id": assigned_id,
            "hash": compute_section_hash(cloned),
            "snapshot": snap,
            "modified": updated.get("modified"),
        }

    # ------------------------------------------------------------------
    # Two-way Sync (Manual UI Edit Detection)
    # ------------------------------------------------------------------

    async def pull_and_diff(
        self,
        page: str,
        *,
        update_baseline: bool = True,
    ) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        return diff_page_against_state(
            page,
            tree,
            self.state,
            live_modified=doc.get("modified"),
            update_baseline=update_baseline,
        )

    # ------------------------------------------------------------------
    # History / Native Frappe Builder Snapshots & Undo
    # ------------------------------------------------------------------

    async def snapshot(self, page: str, label: str | None = None) -> dict[str, Any]:
        snap_name = await self.client.run_doc_method(
            PAGE_DOCTYPE,
            page,
            "create_manual_snapshot",
            {"label": label or "fbmcp:manual"},
        )
        return {
            "page": page,
            "snapshot": snap_name,
            "label": label or "fbmcp:manual",
            "created": bool(snap_name),
        }

    async def list_snapshots(self, page: str, *, limit: int = 20) -> dict[str, Any]:
        rows = await self.client.list_docs(
            SNAPSHOT_DOCTYPE,
            fields=["name", "label", "snapshot_type", "creation"],
            filters={"reference_doctype": PAGE_DOCTYPE, "reference_name": page},
            order_by="creation desc",
            limit=limit,
        )
        return {"page": page, "snapshots": rows, "count": len(rows)}

    async def undo(self, page: str, snapshot_id: str | None = None) -> dict[str, Any]:
        target_snap = snapshot_id
        if not target_snap:
            snaps = await self.list_snapshots(page, limit=1)
            if not snaps["snapshots"]:
                raise NotFoundError(f"No snapshots exist for page {page!r}.")
            target_snap = str(snaps["snapshots"][0]["name"])

        result = await self.client.run_doc_method(
            PAGE_DOCTYPE,
            page,
            "restore_snapshot",
            {"snapshot": target_snap},
        )
        # Re-read restored draft so local state reflects the undone tree
        doc, tree = await self._get_page_and_tree(page)
        self.state.record_page_snapshot(page, tree, modified=doc.get("modified"))
        return {
            "page": page,
            "restored_snapshot": target_snap,
            "warnings": (result or {}).get("warnings", []) if isinstance(result, dict) else [],
            "sections": list_section_outlines(tree),
            "modified": doc.get("modified"),
        }

    # ------------------------------------------------------------------
    # Theme Tokens (shadcn CSS vars <-> Builder Token)
    # ------------------------------------------------------------------

    async def get_theme_tokens(self, *, group: str | None = None) -> dict[str, Any]:
        filters = {"group": group} if group else None
        rows = await self.client.list_docs(
            TOKEN_DOCTYPE,
            fields=["name", "token_name", "type", "value", "dark_value", "group"],
            filters=filters,
            order_by="token_name asc",
            limit=200,
        )
        enriched = [
            {
                **row,
                "css_var": f"var(--{row['name']})",
                "shadcn_var": f"--{row.get('token_name') or row['name']}",
            }
            for row in rows
        ]
        return {
            "tokens": enriched,
            "count": len(enriched),
            "css": tokens_to_css(enriched),
        }

    async def set_theme_tokens(
        self,
        tokens: dict[str, str | dict[str, Any]],
        *,
        namespace: str = "",
        group: str = "shadcn-theme",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(tokens, dict) or not tokens:
            raise ValidationError("tokens must be a non-empty object mapping variable names to values.")

        normalized = [
            normalize_token_spec(k, v, namespace=namespace, default_group=group)
            for k, v in tokens.items()
        ]
        existing_rows = await self.client.list_docs(
            TOKEN_DOCTYPE,
            fields=["name", "token_name", "type", "value", "dark_value", "group"],
            limit=500,
        )
        # Frappe Builder Tokens use UUID `name` and store the logical variable name in `token_name`.
        existing_by_key: dict[str, dict[str, Any]] = {}
        for row in existing_rows:
            if tok_name := row.get("token_name"):
                existing_by_key[str(tok_name)] = row
            existing_by_key[str(row["name"])] = row

        plan: list[dict[str, Any]] = []
        for spec in normalized:
            logical_name = spec["token_name"]
            existing = existing_by_key.get(logical_name)
            if existing is not None:
                action = "update"
                doc_name = str(existing["name"])
                if not dry_run:
                    saved = await self.client.update_doc(
                        TOKEN_DOCTYPE,
                        doc_name,
                        {
                            "token_name": spec["token_name"],
                            "type": spec["type"],
                            "value": spec["value"],
                            "dark_value": spec["dark_value"],
                            "group": spec["group"],
                        },
                    )
                    doc_name = str(saved.get("name") or doc_name)
            else:
                action = "create"
                doc_name = spec["name"]
                if not dry_run:
                    saved = await self.client.create_doc(TOKEN_DOCTYPE, spec)
                    doc_name = str(saved.get("name") or doc_name)
            plan.append(
                {
                    "action": action,
                    **spec,
                    "name": doc_name,
                    "css_var": f"var(--{doc_name})",
                    "shadcn_var": f"--{logical_name}",
                }
            )

        return {
            "dry_run": dry_run,
            "count": len(plan),
            "changes": plan,
            "css": tokens_to_css(plan),
        }

    # ------------------------------------------------------------------
    # GSAP Effects & Live Preview Bundler
    # ------------------------------------------------------------------

    def list_gsap_effects(self) -> dict[str, Any]:
        effects = [spec.to_summary() for spec in self.gsap.list_effects()]
        return {
            "library_dir": str(self.gsap.library_dir),
            "effects": effects,
            "count": len(effects),
        }

    async def sync_gsap(self, page: str) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        usages = collect_page_gsap_usages(tree)
        effect_ids = list(dict.fromkeys(u["effect"] for u in usages))
        script_name = gsap_script_name_for_page(page)

        existing_links: list[dict[str, Any]] = list(doc.get("client_scripts") or [])
        has_effects = bool(effect_ids)

        new_head_html = upsert_gsap_head_html(
            doc.get("head_html"),
            core_src=self.settings.gsap_core_src,
            scrolltrigger_src=self.settings.gsap_scrolltrigger_src,
            enabled=has_effects,
        )

        if has_effects:
            bundle_js = build_gsap_preview_bundle(effect_ids, self.gsap)
            # Upsert Builder Client Script
            try:
                await self.client.get_doc(SCRIPT_DOCTYPE, script_name)
                await self.client.update_doc(
                    SCRIPT_DOCTYPE,
                    script_name,
                    {"script_type": "JavaScript", "script": bundle_js},
                )
            except NotFoundError:
                await self.client.create_doc(
                    SCRIPT_DOCTYPE,
                    {
                        "name": script_name,
                        "script_type": "JavaScript",
                        "script": bundle_js,
                    },
                )

            linked_names = {str(row.get("builder_script")) for row in existing_links}
            updated_links = [
                {"builder_script": row["builder_script"]}
                for row in existing_links
                if row.get("builder_script")
            ]
            if script_name not in linked_names:
                updated_links.append({"builder_script": script_name})
        else:
            updated_links = [
                {"builder_script": row["builder_script"]}
                for row in existing_links
                if row.get("builder_script") and row.get("builder_script") != script_name
            ]

        update_payload: dict[str, Any] = {
            "head_html": new_head_html,
            "client_scripts": updated_links,
        }
        if doc.get("modified"):
            update_payload["modified"] = doc["modified"]

        updated = await self.client.update_doc(PAGE_DOCTYPE, page, update_payload)
        return {
            "page": page,
            "effects_bundled": effect_ids,
            "usage_count": len(usages),
            "client_script": script_name if has_effects else None,
            "gsap_enabled": has_effects,
            "modified": updated.get("modified"),
        }

    # ------------------------------------------------------------------
    # Preview & Publishing (Draft-First)
    # ------------------------------------------------------------------

    async def get_preview_url(
        self,
        page: str,
        *,
        color_scheme: str | None = None,
    ) -> dict[str, Any]:
        doc = await self.client.get_doc(PAGE_DOCTYPE, page)
        params: dict[str, str] = {"page": page}
        if color_scheme in ("light", "dark"):
            params["prefers_color_scheme"] = color_scheme
        preview_url = (
            f"{self.settings.frappe_url}/api/method/builder.api.get_page_preview_html?"
            f"{urlencode(params)}"
        )
        route = str(doc.get("route") or "").lstrip("/")
        route_url = f"{self.settings.frappe_url}/{route}" if route else self.settings.frappe_url
        return {
            "page": page,
            "preview_url": preview_url,
            "route_url": route_url,
            "published": bool(doc.get("published")),
            "staging": bool(doc.get("staging")),
            "auth_header_hint": (
                "Pass `Authorization: token <FRAPPE_API_KEY>:<FRAPPE_API_SECRET>` when fetching "
                "preview_url with Playwright or curl."
            ),
        }

    async def publish_to_staging(self, page: str) -> dict[str, Any]:
        route = await self.client.run_doc_method(PAGE_DOCTYPE, page, "publish_to_staging")
        clean = str(route or "").lstrip("/")
        return {
            "page": page,
            "status": "staging",
            "route": clean,
            "url": f"{self.settings.frappe_url}/{clean}",
        }

    async def publish(self, page: str) -> dict[str, Any]:
        if not self.settings.allow_publish:
            raise PublishDisabledError(
                "Live publishing is disabled (FBMCP_ALLOW_PUBLISH=false). "
                "Use publish_to_staging for preview routes or publish manually in Frappe Builder."
            )
        route = await self.client.run_doc_method(PAGE_DOCTYPE, page, "publish")
        clean = str(route or "").lstrip("/")
        return {
            "page": page,
            "status": "published",
            "route": clean,
            "url": f"{self.settings.frappe_url}/{clean}",
        }

    async def unpublish(self, page: str) -> dict[str, Any]:
        await self.client.run_doc_method(PAGE_DOCTYPE, page, "unpublish")
        return {"page": page, "status": "draft"}

    # ------------------------------------------------------------------
    # Phase 2 Design IR Export
    # ------------------------------------------------------------------

    async def export_page(self, page: str) -> dict[str, Any]:
        doc, tree = await self._get_page_and_tree(page)
        tokens_resp = await self.get_theme_tokens()
        usages = collect_page_gsap_usages(tree)
        effects_used = list(dict.fromkeys(u["effect"] for u in usages))

        sections_ir: list[DesignSectionIR] = []
        for idx, child in enumerate(tree.root.get("children") or []):
            if not isinstance(child, dict):
                continue
            meta = collect_section_metadata(child)
            sections_ir.append(
                DesignSectionIR(
                    section_id=meta["section_id"],
                    index=idx,
                    name=meta["name"],
                    el=meta["el"],
                    hash=meta["hash"],
                    block_count=meta["block_count"],
                    shadcn_components=meta["shadcn"],
                    gsap_effects=meta["gsap"],
                    tree=section_to_compact(child),
                )
            )

        ir = DesignPageIR(
            page_name=str(doc.get("name", page)),
            route=str(doc.get("route") or ""),
            published=bool(doc.get("published")),
            staging=bool(doc.get("staging")),
            modified=doc.get("modified"),
            seo=PageSeoIR(
                page_title=doc.get("page_title"),
                meta_description=doc.get("meta_description"),
                canonical_url=doc.get("canonical_url"),
                language=doc.get("language"),
                disable_indexing=bool(doc.get("disable_indexing")),
            ),
            theme_tokens=[ThemeTokenIR(**tok) for tok in tokens_resp["tokens"]],
            theme_css=tokens_resp["css"],
            gsap_effects_used=effects_used,
            gsap_usages=[GsapEffectUsageIR(**u) for u in usages],
            sections=sections_ir,
        )
        return ir.model_dump()
