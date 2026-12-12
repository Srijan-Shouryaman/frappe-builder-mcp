"""Contract tests against an in-memory stateful Frappe Builder REST simulator."""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

from frappe_builder_mcp.client import FrappeClient
from frappe_builder_mcp.config import Settings
from frappe_builder_mcp.errors import ConflictError, PublishDisabledError
from frappe_builder_mcp.service import FrappeBuilderService

SEED_LIBRARY_DIR = Path(__file__).resolve().parents[2] / "library" / "gsap"


class FakeFrappeServer:
    """In-memory mock matching Frappe Builder's real REST & run_doc_method contracts."""

    def __init__(self) -> None:
        self.docs: dict[str, dict[str, dict[str, Any]]] = {
            "Builder Page": {},
            "Builder Snapshot": {},
            "Builder Token": {},
            "Builder Client Script": {},
        }
        self._tick = 0

    def _next_modified(self) -> str:
        self._tick += 1
        return f"2026-12-12 21:00:{self._tick:02d}.000000"

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _json_resp(self, status: int, payload: Any) -> httpx.Response:
        return httpx.Response(
            status_code=status,
            headers={"content-type": "application/json"},
            content=json.dumps(payload).encode("utf-8"),
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)

        # Standalone methods
        if path == "/api/method/run_doc_method" and request.method == "POST":
            return self._handle_run_doc_method(json.loads(request.content.decode("utf-8")))

        if path == "/api/method/builder.api.get_page_preview_html":
            page = request.url.params.get("page", "")
            return httpx.Response(200, text=f"<html><body>Preview of {page}</body></html>")

        # Resource CRUD: /api/resource/<Doctype>[/<Name>]
        if path.startswith("/api/resource/"):
            rest = path[len("/api/resource/") :]
            parts = rest.split("/", 1)
            doctype = parts[0]
            docname = parts[1] if len(parts) > 1 else None
            store = self.docs.setdefault(doctype, {})

            if request.method == "GET" and docname is None:
                rows = list(store.values())
                raw_filters = request.url.params.get("filters")
                if raw_filters:
                    flt = json.loads(raw_filters)
                    if isinstance(flt, dict):
                        rows = [
                            r for r in rows if all(r.get(k) == v for k, v in flt.items())
                        ]
                return self._json_resp(200, {"data": copy.deepcopy(rows)})

            if request.method == "GET" and docname is not None:
                if docname not in store:
                    return self._json_resp(
                        404, {"exc_type": "DoesNotExistError", "message": f"{doctype} {docname} not found"}
                    )
                return self._json_resp(200, {"data": copy.deepcopy(store[docname])})

            if request.method == "POST" and docname is None:
                body = json.loads(request.content.decode("utf-8"))
                name = body.get("name") or body.get("page_name") or f"{doctype.lower().replace(' ', '-')}-{len(store) + 1}"
                doc = copy.deepcopy(body)
                doc["name"] = name
                doc["creation"] = self._next_modified()
                doc["modified"] = doc["creation"]
                if doctype == "Builder Page":
                    doc.setdefault("page_name", name)
                    doc.setdefault("published", 0)
                    doc.setdefault("staging", 0)
                    doc.setdefault("client_scripts", [])
                    doc.setdefault("head_html", "")
                if doctype == "Builder Client Script":
                    doc["public_url"] = f"/files/page_scripts/{name}.js"
                store[name] = doc
                return self._json_resp(200, {"data": copy.deepcopy(doc)})

            if request.method == "PUT" and docname is not None:
                if docname not in store:
                    return self._json_resp(
                        404, {"exc_type": "DoesNotExistError", "message": "Not found"}
                    )
                body = json.loads(request.content.decode("utf-8"))
                existing = store[docname]
                if "modified" in body and body["modified"] != existing["modified"]:
                    return self._json_resp(
                        409,
                        {
                            "exc_type": "TimestampMismatchError",
                            "message": "Document has been modified after you have opened it",
                        },
                    )
                existing.update({k: v for k, v in body.items() if k != "modified"})
                existing["modified"] = self._next_modified()
                return self._json_resp(200, {"data": copy.deepcopy(existing)})

            if request.method == "DELETE" and docname is not None:
                store.pop(docname, None)
                return self._json_resp(200, {"message": "ok"})

        return self._json_resp(404, {"message": f"Unhandled route {request.method} {path}"})

    def _handle_run_doc_method(self, body: dict[str, Any]) -> httpx.Response:
        doctype = body["dt"]
        name = body["dn"]
        method = body["method"]
        raw_args = body.get("args")
        args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})

        doc = self.docs.get(doctype, {}).get(name)
        if not doc:
            return self._json_resp(404, {"exc_type": "DoesNotExistError", "message": "Page not found"})

        if method == "create_manual_snapshot":
            content = doc.get("draft_blocks") or doc.get("blocks")
            if not content:
                return self._json_resp(200, {"message": None})
            snap_name = f"snap-{len(self.docs['Builder Snapshot']) + 1}"
            field = "draft_blocks" if doc.get("draft_blocks") else "blocks"
            self.docs["Builder Snapshot"][snap_name] = {
                "name": snap_name,
                "reference_doctype": doctype,
                "reference_name": name,
                "snapshot_type": "Manual",
                "label": args.get("label"),
                "creation": self._next_modified(),
                "data": json.dumps({field: content}),
            }
            return self._json_resp(200, {"message": snap_name})

        if method == "restore_snapshot":
            snap_name = args["snapshot"]
            snap = self.docs["Builder Snapshot"].get(snap_name)
            if not snap:
                return self._json_resp(404, {"exc_type": "DoesNotExistError", "message": "Snapshot not found"})
            data = json.loads(snap["data"])
            doc["draft_blocks"] = data.get("draft_blocks") or data.get("blocks")
            doc["modified"] = self._next_modified()
            return self._json_resp(200, {"message": {"draft_blocks": doc["draft_blocks"], "warnings": []}})

        if method == "publish_to_staging":
            doc["staging"] = 1
            if doc.get("draft_blocks"):
                doc["blocks"] = doc["draft_blocks"]
                doc["draft_blocks"] = None
            doc["modified"] = self._next_modified()
            return self._json_resp(200, {"message": doc["route"]})

        if method == "publish":
            doc["published"] = 1
            doc["staging"] = 0
            if doc.get("draft_blocks"):
                doc["blocks"] = doc["draft_blocks"]
                doc["draft_blocks"] = None
            doc["modified"] = self._next_modified()
            return self._json_resp(200, {"message": doc["route"]})

        if method == "unpublish":
            doc["published"] = 0
            doc["staging"] = 0
            doc["modified"] = self._next_modified()
            return self._json_resp(200, {"message": None})

        return self._json_resp(400, {"message": f"Unknown doc method {method}"})


def _make_service(
    tmp_path: Path, fake: FakeFrappeServer, *, allow_publish: bool = False
) -> FrappeBuilderService:
    settings = Settings(
        FRAPPE_URL="http://frappe.test",
        FRAPPE_API_KEY="key",
        FRAPPE_API_SECRET="secret",
        FBMCP_ALLOW_PUBLISH=allow_publish,
        GSAP_LIBRARY_DIR=SEED_LIBRARY_DIR,
        FBMCP_STATE_DIR=tmp_path / ".fbmcp",
    )
    client = FrappeClient(settings, transport=fake.transport())
    return FrappeBuilderService(settings, client)


def test_full_section_conflict_snapshot_undo_theme_gsap_and_export_flow(tmp_path: Path):
    async def _run():
        fake = FakeFrappeServer()
        svc = _make_service(tmp_path, fake, allow_publish=False)

        # 1. Create draft page
        created = await svc.create_page(
            title="Acme Launch",
            route="/acme-launch",
            page_name="acme-launch",
            seo={"meta_description": "Flashy landing page"},
        )
        assert created["page"] == "acme-launch"
        assert created["published"] is False
        assert fake.docs["Builder Page"]["acme-launch"]["blocks"] == "[]"

        # 2. Add 2 sections (hero with GSAP fade-up + pricing with shadcn Card)
        hero = await svc.add_section(
            "acme-launch",
            {
                "el": "section",
                "name": "Hero",
                "style": {"width": "100%", "padding": "80px 24px"},
                "attrs": {"data-section-id": "hero", "data-gsap": "fade-up"},
                "c": [{"el": "h1", "text": "Build Faster"}],
            },
        )
        pricing = await svc.add_section(
            "acme-launch",
            {
                "el": "section",
                "name": "Pricing",
                "attrs": {
                    "data-section-id": "pricing",
                    "data-shadcn": "Card",
                    "data-gsap": "parallax-y",
                    "data-gsap-opts": '{"speed": -50}',
                },
                "c": [{"el": "h2", "text": "Simple Pricing"}],
            },
        )
        assert hero["section_id"] == "hero"
        assert pricing["section_id"] == "pricing"

        outline = await svc.list_sections("acme-launch")
        assert [s["section_id"] for s in outline["sections"]] == ["hero", "pricing"]
        assert outline["sections"][0]["gsap"] == ["fade-up"]
        assert outline["sections"][1]["shadcn"] == ["Card"]

        # 3. Simulate a human editing the hero headline directly in Frappe Builder UI
        live_page = fake.docs["Builder Page"]["acme-launch"]
        raw_tree = json.loads(live_page["draft_blocks"])
        raw_tree["children"][0]["children"][0]["innerHTML"] = "Human Tweaked Headline"
        live_page["draft_blocks"] = json.dumps(raw_tree)
        live_page["modified"] = fake._next_modified()

        # 4. Agent tries to overwrite hero with stale hash -> MUST raise ConflictError
        with pytest.raises(ConflictError) as conflict:
            await svc.update_section(
                "acme-launch",
                "hero",
                {"el": "section", "c": [{"el": "h1", "text": "Agent Overwrite"}]},
                expected_hash=hero["hash"],
            )
        assert conflict.value.details["section_id"] == "hero"
        assert any(
            d.get("after") == "Human Tweaked Headline"
            for d in conflict.value.details["diff"]
        )

        # 5. pull_and_diff reports modified_by_user, then patch_block succeeds with fresh hash
        diff_report = await svc.pull_and_diff("acme-launch")
        assert diff_report["has_user_changes"] is True
        hero_diff = next(s for s in diff_report["sections"] if s["section_id"] == "hero")
        assert hero_diff["status"] == "modified_by_user"

        fresh_hero = await svc.get_section("acme-launch", "hero")
        h1_ref = fresh_hero["section"]["c"][0]["ref"]
        patched = await svc.patch_block(
            "acme-launch",
            h1_ref,
            expected_hash=fresh_hero["hash"],
            text="Human + Agent Final Headline",
            style={"font-size": 64},
        )
        assert patched["block"]["text"] == "Human + Agent Final Headline"
        assert patched["block"]["style"]["fontSize"] == "64px"
        assert patched["snapshot"] is not None

        # 6. Undo restores the pre-patch draft snapshot non-destructively
        snaps = await svc.list_snapshots("acme-launch")
        assert snaps["count"] >= 2
        undone = await svc.undo("acme-launch", snapshot_id=patched["snapshot"])
        assert undone["restored_snapshot"] == patched["snapshot"]
        restored_hero = await svc.get_section("acme-launch", "hero")
        assert restored_hero["section"]["c"][0]["text"] == "Human Tweaked Headline"

        # 7. Theme tokens (dry_run + real upsert)
        dry = await svc.set_theme_tokens(
            {"--primary": {"value": "#18181b", "dark": "#fafafa"}, "radius": "0.5rem"},
            dry_run=True,
        )
        assert dry["dry_run"] is True
        assert fake.docs["Builder Token"] == {}

        applied_tokens = await svc.set_theme_tokens(
            {"--primary": {"value": "#18181b", "dark": "#fafafa"}, "radius": "0.5rem"}
        )
        assert applied_tokens["count"] == 2
        fetched_tokens = await svc.get_theme_tokens()
        assert fetched_tokens["count"] == 2
        assert "--primary: #18181b;" in fetched_tokens["css"]

        # 8. GSAP sync bundles both used effects + injects idempotent head_html tags
        synced = await svc.sync_gsap("acme-launch")
        assert synced["effects_bundled"] == ["fade-up", "parallax-y"]
        assert synced["client_script"] == "fbmcp-gsap-acme-launch"
        script_doc = fake.docs["Builder Client Script"]["fbmcp-gsap-acme-launch"]
        assert 'registry["fade-up"]' in script_doc["script"]
        assert 'registry["parallax-y"]' in script_doc["script"]
        assert "fbmcp:gsap:start" in fake.docs["Builder Page"]["acme-launch"]["head_html"]

        # 9. Preview URL + Staging works; live publish blocked by default
        preview = await svc.get_preview_url("acme-launch", color_scheme="dark")
        assert "get_page_preview_html" in preview["preview_url"]
        assert "prefers_color_scheme=dark" in preview["preview_url"]

        with pytest.raises(PublishDisabledError):
            await svc.publish("acme-launch")

        staged = await svc.publish_to_staging("acme-launch")
        assert staged["status"] == "staging"
        assert staged["url"] == "http://frappe.test/acme-launch"

        # 10. Export Design IR for Phase 2 Coder
        exported = await svc.export_page("acme-launch")
        assert exported["ir_version"] == "1.0"
        assert exported["source_canvas"] == "frappe-builder"
        assert len(exported["sections"]) == 2
        assert exported["gsap_effects_used"] == ["fade-up", "parallax-y"]
        assert exported["seo"]["meta_description"] == "Flashy landing page"
        assert len(exported["theme_tokens"]) == 2

        # 11. Allow publish when explicitly configured
        svc_pub = _make_service(tmp_path, fake, allow_publish=True)
        published = await svc_pub.publish("acme-launch")
        assert published["status"] == "published"
        unpublished = await svc_pub.unpublish("acme-launch")
        assert unpublished["status"] == "draft"

        await svc.client.aclose()
        await svc_pub.client.aclose()

    asyncio.run(_run())
