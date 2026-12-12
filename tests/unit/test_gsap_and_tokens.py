"""Unit tests for GSAP library bundler and shadcn Builder Token mapping."""

from pathlib import Path

import pytest

from frappe_builder_mcp.errors import ValidationError
from frappe_builder_mcp.gsap import (
    GSAP_HEAD_END,
    GSAP_HEAD_START,
    GsapLibrary,
    build_gsap_preview_bundle,
    upsert_gsap_head_html,
)
from frappe_builder_mcp.tokens import normalize_token_spec, tokens_to_css

SEED_LIBRARY_DIR = Path(__file__).resolve().parents[2] / "library" / "gsap"


def test_seed_gsap_library_loads_and_bundles_only_requested_effects():
    lib = GsapLibrary(SEED_LIBRARY_DIR)
    assert {"fade-up", "parallax-y"}.issubset(lib.known_ids())

    bundle = build_gsap_preview_bundle(["fade-up"], lib)
    assert 'registry["fade-up"]' in bundle
    assert 'registry["parallax-y"]' not in bundle
    assert "prefers-reduced-motion: no-preference" in bundle

    with pytest.raises(ValidationError):
        build_gsap_preview_bundle(["does-not-exist"], lib)


def test_upsert_gsap_head_html_is_idempotent_and_cleanly_removable():
    existing = '<link rel="preconnect" href="https://fonts.googleapis.com">'
    once = upsert_gsap_head_html(
        existing,
        core_src="https://cdn.example/gsap.min.js",
        scrolltrigger_src="https://cdn.example/ScrollTrigger.min.js",
        enabled=True,
    )
    twice = upsert_gsap_head_html(
        once,
        core_src="https://cdn.example/gsap-v2.min.js",
        scrolltrigger_src="https://cdn.example/ScrollTrigger-v2.min.js",
        enabled=True,
    )
    assert twice.count(GSAP_HEAD_START) == 1
    assert twice.count(GSAP_HEAD_END) == 1
    assert "gsap-v2.min.js" in twice
    assert "fonts.googleapis.com" in twice

    removed = upsert_gsap_head_html(
        twice,
        core_src="https://cdn.example/gsap-v2.min.js",
        scrolltrigger_src="https://cdn.example/ScrollTrigger-v2.min.js",
        enabled=False,
    )
    assert GSAP_HEAD_START not in removed
    assert removed == existing


def test_shadcn_token_normalization_and_css_export():
    primary = normalize_token_spec("--primary", {"value": "#111827", "dark": "#f9fafb"})
    radius = normalize_token_spec("radius", "0.75rem")
    font = normalize_token_spec("--font-display", "Space Grotesk", namespace="studio-")

    assert primary["name"] == "primary"
    assert primary["type"] == "Color"
    assert primary["dark_value"] == "#f9fafb"
    assert radius["type"] == "Dimension"
    assert font["name"] == "studio-font-display"
    assert font["type"] == "Font"

    css = tokens_to_css([primary, radius, font])
    assert "--primary: #111827;" in css
    assert ".dark {\n  --primary: #f9fafb;\n}" in css
    assert "--radius: 0.75rem;" in css
    assert "--studio-font-display: Space Grotesk;" in css
