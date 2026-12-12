"""GSAP effect catalog loader, head_html CDN tag injector, and preview bundle builder."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ValidationError

GSAP_HEAD_START = "<!-- fbmcp:gsap:start -->"
GSAP_HEAD_END = "<!-- fbmcp:gsap:end -->"
GSAP_HEAD_RE = re.compile(
    re.escape(GSAP_HEAD_START) + r".*?" + re.escape(GSAP_HEAD_END),
    re.DOTALL,
)

GSAP_RUNTIME_JS = """(function () {
  function bootFbmcpGsap() {
    if (typeof window.gsap === "undefined") {
      return;
    }
    var gsap = window.gsap;
    if (typeof window.ScrollTrigger !== "undefined") {
      gsap.registerPlugin(window.ScrollTrigger);
    }
    var registry = window.__FBMCP_GSAP_EFFECTS || {};
    var nodes = document.querySelectorAll("[data-gsap]");
    if (!nodes.length) {
      return;
    }

    if (window.__FBMCP_GSAP_MM && typeof window.__FBMCP_GSAP_MM.revert === "function") {
      window.__FBMCP_GSAP_MM.revert();
    }

    var mm = gsap.matchMedia();
    window.__FBMCP_GSAP_MM = mm;

    mm.add("(prefers-reduced-motion: no-preference)", function () {
      nodes.forEach(function (el) {
        var effectId = (el.getAttribute("data-gsap") || "").trim();
        var runner = registry[effectId];
        if (typeof runner !== "function") {
          return;
        }
        var opts = {};
        var rawOpts = el.getAttribute("data-gsap-opts");
        if (rawOpts) {
          try {
            var parsed = JSON.parse(rawOpts);
            if (parsed && typeof parsed === "object") {
              opts = parsed;
            }
          } catch (_err) {
            opts = {};
          }
        }
        runner(el, opts, gsap);
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootFbmcpGsap, { once: true });
  } else {
    bootFbmcpGsap();
  }
})();
"""


@dataclass
class GsapEffectSpec:
    effect_id: str
    name: str
    description: str
    surface: list[str]
    properties: dict[str, Any]
    preview_js: str

    def to_summary(self) -> dict[str, Any]:
        return {
            "id": self.effect_id,
            "name": self.name,
            "description": self.description,
            "surface": self.surface,
            "properties": self.properties,
        }


class GsapLibrary:
    """Loads paired GSAP effect definitions from `library/gsap/<effect-id>/`."""

    def __init__(self, library_dir: Path) -> None:
        self.library_dir = library_dir

    def list_effects(self) -> list[GsapEffectSpec]:
        if not self.library_dir.exists():
            return []
        specs: list[GsapEffectSpec] = []
        for entry in sorted(self.library_dir.iterdir()):
            if not entry.is_dir():
                continue
            schema_path = entry / "schema.json"
            preview_path = entry / "preview.js"
            if not schema_path.exists() or not preview_path.exists():
                continue
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            effect_id = str(schema.get("id") or entry.name).strip()
            specs.append(
                GsapEffectSpec(
                    effect_id=effect_id,
                    name=str(schema.get("name") or effect_id),
                    description=str(schema.get("description") or ""),
                    surface=list(schema.get("surface") or ["landing"]),
                    properties=dict(schema.get("properties") or {}),
                    preview_js=preview_path.read_text(encoding="utf-8"),
                )
            )
        return specs

    def effect_map(self) -> dict[str, GsapEffectSpec]:
        return {spec.effect_id: spec for spec in self.list_effects()}

    def known_ids(self) -> set[str]:
        return set(self.effect_map().keys())


def upsert_gsap_head_html(
    existing_head_html: str | None,
    *,
    core_src: str,
    scrolltrigger_src: str,
    enabled: bool,
) -> str:
    """Insert, replace, or remove the marker-delimited GSAP CDN tags in `head_html`."""
    current = existing_head_html or ""
    cleaned = GSAP_HEAD_RE.sub("", current).strip()
    if not enabled:
        return cleaned

    block = "\n".join(
        [
            GSAP_HEAD_START,
            f'<script src="{core_src}" defer></script>',
            f'<script src="{scrolltrigger_src}" defer></script>',
            GSAP_HEAD_END,
        ]
    )
    if not cleaned:
        return block
    return f"{cleaned}\n{block}"


def build_gsap_preview_bundle(
    effect_ids: list[str],
    library: GsapLibrary,
) -> str:
    """Bundle only the referenced effects' `preview.js` plus the matchMedia runtime."""
    catalog = library.effect_map()
    unique_ids = list(dict.fromkeys(effect_ids))
    missing = [eid for eid in unique_ids if eid not in catalog]
    if missing:
        raise ValidationError(
            f"Unknown GSAP effect(s): {', '.join(missing)}.",
            details={"missing": missing, "available": sorted(catalog.keys())},
        )

    parts = [
        "/* Auto-generated by frappe-builder-mcp — do not edit manually */",
    ]
    for eid in unique_ids:
        parts.append(f"/* effect: {eid} */\n{catalog[eid].preview_js.strip()}")
    parts.append(GSAP_RUNTIME_JS.strip())
    return "\n\n".join(parts) + "\n"


def gsap_script_name_for_page(page: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", page).strip("-") or "page"
    return f"fbmcp-gsap-{safe}"
