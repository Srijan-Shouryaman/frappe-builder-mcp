"""Unit tests for compact <-> full block codec and style normalization."""

from frappe_builder_mcp.codec import (
    compress_block,
    expand_node,
    merge_attributes,
    merge_styles,
    normalize_styles,
)


def test_normalize_styles_handles_kebab_units_keywords_and_gradients():
    raw = {
        "padding-top": 24,
        "font-size": "18",
        "justify-content": "spaceBetween",
        "background": "linear-gradient(135deg, #111 0%, #333 100%)",
        "font-family": "'Inter', sans-serif",
        "line-height": 1.5,
        "hover:box-shadow": "0 8px 24px rgba(0,0,0,0.2)",
        "--custom-accent": "#ff00aa",
    }
    norm = normalize_styles(raw)
    assert norm["paddingTop"] == "24px"
    assert norm["fontSize"] == "18px"
    assert norm["justifyContent"] == "space-between"
    assert "background" not in norm
    assert norm["backgroundImage"] == "linear-gradient(135deg, #111 0%, #333 100%)"
    assert norm["fontFamily"] == "Inter"
    assert norm["lineHeight"] == 1.5
    assert norm["hover:boxShadow"] == "0 8px 24px rgba(0,0,0,0.2)"
    assert norm["--custom-accent"] == "#ff00aa"


def test_font_family_preserves_css_var_token():
    norm = normalize_styles(
        {
            "fontFamily": "var(--font-display, Inter)",
            "background": "var(--background)",
        }
    )
    assert norm["fontFamily"] == "var(--font-display)"
    assert norm["backgroundColor"] == "var(--background)"
    assert "background" not in norm


def test_expand_auto_adds_border_box_for_full_width_padded_block():
    compact = {
        "el": "section",
        "name": "Hero",
        "style": {"width": "100%", "padding": "64px 24px"},
        "attrs": {
            "href": "/pricing",
            "data-section-id": "hero",
            "data-shadcn": "Card",
            "data-gsap": "fade-up",
        },
        "text": "Hello",
    }
    full = expand_node(compact)
    assert full["blockId"]
    assert full["baseStyles"]["boxSizing"] == "border-box"
    assert full["attributes"] == {"href": "/pricing"}
    assert full["customAttributes"] == {
        "data-section-id": "hero",
        "data-shadcn": "Card",
        "data-gsap": "fade-up",
    }

    recompressed = compress_block(full)
    assert recompressed["el"] == "section"
    assert recompressed["ref"] == full["blockId"]
    assert recompressed["attrs"]["href"] == "/pricing"
    assert recompressed["attrs"]["data-gsap"] == "fade-up"
    assert recompressed["text"] == "Hello"


def test_icon_shorthand_round_trips():
    compact = {"icon": "sparkles", "size": 20, "style": {"color": "var(--primary)"}}
    full = expand_node(compact)
    assert full["element"] == "svg"
    assert full["customAttributes"]["data-lucide"] == "sparkles"
    assert full["baseStyles"]["width"] == "20px"

    again = compress_block(full)
    assert again["icon"] == "sparkles"
    assert again["style"]["color"] == "var(--primary)"
    assert "display" not in again["style"]  # default icon style stripped


def test_merge_styles_and_attributes_support_deletion():
    block = expand_node(
        {
            "el": "div",
            "style": {"padding": "16px", "color": "#fff"},
            "attrs": {"href": "/old", "data-gsap": "fade-up"},
        }
    )
    merge_styles(block, style={"color": None, "margin-top": 12})
    merge_attributes(block, {"href": None, "data-gsap": None, "data-shadcn": "Button"})
    assert "color" not in block["baseStyles"]
    assert block["baseStyles"]["marginTop"] == "12px"
    assert "attributes" not in block
    assert block["customAttributes"] == {"data-shadcn": "Button"}
