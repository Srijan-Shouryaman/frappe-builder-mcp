"""Compact <-> full Frappe Builder block codec and CSS style normalization.

Mirrors Frappe Builder's own `builder/ai/block_codec.py` and `builder/ai/page_writer.py`
so agents communicate in a token-lean format while Frappe Builder receives native,
editor-compatible block JSON.
"""

from __future__ import annotations

import copy
import re
import secrets
from typing import Any

STANDARD_ATTRS: frozenset[str] = frozenset(
    {"src", "darkSrc", "alt", "href", "target", "rel", "title", "value", "type", "placeholder"}
)

KEYWORD_VALUE_FIX: dict[str, str] = {
    "spaceBetween": "space-between",
    "spaceAround": "space-around",
    "spaceEvenly": "space-evenly",
    "flexStart": "flex-start",
    "flexEnd": "flex-end",
    "rowReverse": "row-reverse",
    "columnReverse": "column-reverse",
    "wrapReverse": "wrap-reverse",
    "preWrap": "pre-wrap",
    "preLine": "pre-line",
    "noWrap": "nowrap",
}

LENGTH_PROPS: frozenset[str] = frozenset(
    {
        "padding",
        "paddingTop",
        "paddingRight",
        "paddingBottom",
        "paddingLeft",
        "margin",
        "marginTop",
        "marginRight",
        "marginBottom",
        "marginLeft",
        "top",
        "right",
        "bottom",
        "left",
        "inset",
        "width",
        "height",
        "minWidth",
        "maxWidth",
        "minHeight",
        "maxHeight",
        "fontSize",
        "gap",
        "rowGap",
        "columnGap",
        "borderRadius",
        "borderWidth",
        "letterSpacing",
        "wordSpacing",
        "textIndent",
        "outlineWidth",
        "flexBasis",
    }
)

QUOTE_MEANINGFUL: frozenset[str] = frozenset(
    {"content", "quotes", "gridTemplateAreas", "gridTemplate"}
)

ICON_STYLE_DEFAULTS: dict[str, str | int] = {
    "display": "inline-flex",
    "alignItems": "center",
    "justifyContent": "center",
    "lineHeight": "0",
    "flexShrink": 0,
}

FULL_WIDTH: frozenset[str] = frozenset({"100%", "100vw"})
SIDE_LONGHANDS: tuple[str, ...] = (
    "paddingLeft",
    "paddingRight",
    "paddingInline",
    "borderLeft",
    "borderRight",
)
ZERO_VALUES: frozenset[str] = frozenset({"0", "0px", "none", ""})

BARE_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")
VAR_TOKEN_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)")


def new_block_id() -> str:
    """Generate a 9-character hex blockId matching Frappe Builder's handle format."""
    return secrets.token_hex(5)[:9]


def kebab_to_camel(text: str) -> str:
    return re.sub(r"-([a-z])", lambda m: m.group(1).upper(), text)


def normalize_value(prop: str, value: Any) -> Any:
    """Normalize a single CSS value to match Frappe Builder's stylesheet compiler."""
    if prop == "fontFamily" and isinstance(value, str):
        v = value.replace("'", "").replace('"', "").strip()
        if match := VAR_TOKEN_RE.search(v):
            return f"var({match.group(1)})"
        return v.split(",")[0].strip()

    if isinstance(value, str):
        v = value.strip()
        if prop not in QUOTE_MEANINGFUL:
            v = re.sub(r"^['\"]+", "", v)
            v = re.sub(r"['\"]+$", "", v).strip()
        if v in KEYWORD_VALUE_FIX:
            return KEYWORD_VALUE_FIX[v]
        if prop in LENGTH_PROPS and BARE_NUMBER_RE.match(v) and v != "0":
            return f"{v}px"
        if "(" in v and v.count("(") > v.count(")"):
            v = v.rstrip(", ")
            v += ")" * (v.count("(") - v.count(")"))
        return v

    if isinstance(value, (int, float)) and not isinstance(value, bool) and prop in LENGTH_PROPS and value != 0:
        return f"{value}px"
    return value


def normalize_styles(styles: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize a style dict to Frappe Builder camelCase + valid units."""
    if not isinstance(styles, dict):
        return {}
    out: dict[str, Any] = {}
    for raw_key, value in styles.items():
        if value is None:
            continue
        if raw_key.startswith("--"):
            out[raw_key] = value
            continue
        colon = raw_key.find(":")
        prefix = "" if colon == -1 else raw_key[: colon + 1]
        prop = kebab_to_camel(raw_key if colon == -1 else raw_key[colon + 1 :])
        if prop == "background" and isinstance(value, str):
            if "gradient(" in value:
                prop = "backgroundImage"
            elif value.strip().startswith("var("):
                # Frappe Builder's editor canvas drops `background: var(...)`; use backgroundColor.
                prop = "backgroundColor"
        out[prefix + prop] = normalize_value(prop, value)
    return out


def _has_side_space(styles: dict[str, Any]) -> bool:
    if any(str(styles.get(key) or "0").strip() not in ZERO_VALUES for key in SIDE_LONGHANDS):
        return True
    for key in ("padding", "borderWidth"):
        raw = str(styles.get(key) or "0").strip()
        parts = raw.split()
        sides = parts[1::2] if len(parts) > 1 else parts
        if any(side not in ZERO_VALUES for side in sides):
            return True
    border = str(styles.get("border") or "none").strip().split()
    return bool(border) and border[0] not in ZERO_VALUES


def needs_border_box(block: dict[str, Any]) -> bool:
    """Return True if a full-width block with side padding/border lacks boxSizing."""
    base = block.get("baseStyles") or {}
    if str(base.get("width") or "").strip() not in FULL_WIDTH or base.get("boxSizing"):
        return False
    devices = (base, block.get("tabletStyles") or {}, block.get("mobileStyles") or {})
    return any(_has_side_space(styles) for styles in devices)


def split_attributes(attrs: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split attributes into Frappe Builder's `attributes` vs `customAttributes`."""
    standard: dict[str, Any] = {}
    custom: dict[str, Any] = {}
    if not isinstance(attrs, dict):
        return standard, custom
    for key, value in attrs.items():
        if value is None:
            continue
        if key in STANDARD_ATTRS:
            standard[key] = value
        else:
            custom[key] = value
    return standard, custom


def merge_attributes(block: dict[str, Any], attrs: dict[str, Any]) -> None:
    """Merge attribute updates into `attributes` / `customAttributes` (`None` deletes)."""
    for key, value in attrs.items():
        target = "attributes" if key in STANDARD_ATTRS else "customAttributes"
        other = "customAttributes" if target == "attributes" else "attributes"
        if other in block and isinstance(block[other], dict):
            block[other].pop(key, None)
            if not block[other]:
                block.pop(other, None)
        if value is None:
            if target in block and isinstance(block[target], dict):
                block[target].pop(key, None)
                if not block[target]:
                    block.pop(target, None)
        else:
            block.setdefault(target, {})[key] = value


def merge_styles(
    block: dict[str, Any],
    *,
    style: dict[str, Any] | None = None,
    m_style: dict[str, Any] | None = None,
    t_style: dict[str, Any] | None = None,
) -> None:
    """Merge responsive style patches onto a full block (`None` removes a property)."""
    for patch, block_key in (
        (style, "baseStyles"),
        (m_style, "mobileStyles"),
        (t_style, "tabletStyles"),
    ):
        if patch is None:
            continue
        target = block.setdefault(block_key, {})
        # Handle deletions first (matching either raw or normalized key)
        for raw_key, value in patch.items():
            if value is None:
                norm_key = raw_key if raw_key.startswith("--") else _normalize_style_key(raw_key)
                target.pop(raw_key, None)
                target.pop(norm_key, None)
        normalized = normalize_styles({k: v for k, v in patch.items() if v is not None})
        target.update(normalized)
        if not target:
            block.pop(block_key, None)
    if needs_border_box(block):
        block.setdefault("baseStyles", {})["boxSizing"] = "border-box"


def _normalize_style_key(raw_key: str) -> str:
    colon = raw_key.find(":")
    prefix = "" if colon == -1 else raw_key[: colon + 1]
    prop = kebab_to_camel(raw_key if colon == -1 else raw_key[colon + 1 :])
    return prefix + prop


def get_merged_attrs(block: dict[str, Any]) -> dict[str, Any]:
    """Return combined attributes + customAttributes for inspection."""
    out: dict[str, Any] = {}
    if isinstance(block.get("attributes"), dict):
        out.update(block["attributes"])
    if isinstance(block.get("customAttributes"), dict):
        out.update(block["customAttributes"])
    return out


def compress_block(block: dict[str, Any]) -> dict[str, Any]:
    """Compress a full Frappe Builder block into the token-lean compact node format."""
    if not isinstance(block, dict):
        return block

    custom = block.get("customAttributes") or {}
    if custom.get("data-lucide") and block.get("element") == "svg":
        icon: dict[str, Any] = {"icon": custom["data-lucide"]}
        if block.get("blockId"):
            icon["ref"] = block["blockId"]
        if block.get("blockName"):
            icon["name"] = block["blockName"]
        style = {
            k: v
            for k, v in (block.get("baseStyles") or {}).items()
            if ICON_STYLE_DEFAULTS.get(k) != v
        }
        if style:
            icon["style"] = style
        extra_attrs = {k: v for k, v in get_merged_attrs(block).items() if k != "data-lucide"}
        if extra_attrs:
            icon["attrs"] = extra_attrs
        if block.get("mobileStyles"):
            icon["m_style"] = copy.deepcopy(block["mobileStyles"])
        if block.get("tabletStyles"):
            icon["t_style"] = copy.deepcopy(block["tabletStyles"])
        if block.get("classes"):
            icon["classes"] = list(block["classes"])
        return icon

    out: dict[str, Any] = {}
    if block.get("element"):
        out["el"] = block["element"]
    if block.get("blockId"):
        out["ref"] = block["blockId"]
    if block.get("blockName"):
        out["name"] = block["blockName"]

    if block.get("baseStyles"):
        out["style"] = copy.deepcopy(block["baseStyles"])
    if block.get("tabletStyles"):
        out["t_style"] = copy.deepcopy(block["tabletStyles"])
    if block.get("mobileStyles"):
        out["m_style"] = copy.deepcopy(block["mobileStyles"])

    merged_attrs = get_merged_attrs(block)
    if merged_attrs:
        out["attrs"] = merged_attrs

    if block.get("classes"):
        out["classes"] = list(block["classes"])
    if block.get("innerHTML") is not None and block.get("innerHTML") != "":
        out["text"] = block["innerHTML"]
    if block.get("extendedFromComponent"):
        out["component"] = block["extendedFromComponent"]

    children = [
        compress_block(child)
        for child in (block.get("children") or [])
        if isinstance(child, dict)
    ]
    if children:
        out["c"] = children
    return out


def expand_node(node: dict[str, Any], *, is_root: bool = False) -> dict[str, Any]:
    """Expand a compact node (or already-full block) into native Frappe Builder block JSON."""
    if not isinstance(node, dict):
        raise TypeError("Block node must be a dict")

    # Already a full block shape: normalize in place on a deep copy
    if "element" in node and "el" not in node and "icon" not in node:
        block = copy.deepcopy(node)
        block["blockId"] = "root" if is_root else (block.get("blockId") or new_block_id())
        if is_root:
            block["originalElement"] = "body"
        if "baseStyles" in block:
            block["baseStyles"] = normalize_styles(block["baseStyles"])
        if "mobileStyles" in block:
            block["mobileStyles"] = normalize_styles(block["mobileStyles"])
        if "tabletStyles" in block:
            block["tabletStyles"] = normalize_styles(block["tabletStyles"])
        # Ensure standard/custom attribute split is clean
        merged = get_merged_attrs(block)
        block.pop("attributes", None)
        block.pop("customAttributes", None)
        std, cust = split_attributes(merged)
        if std:
            block["attributes"] = std
        if cust:
            block["customAttributes"] = cust
        if isinstance(block.get("children"), list):
            block["children"] = [
                expand_node(c) for c in block["children"] if isinstance(c, dict)
            ]
        else:
            block["children"] = []
        if needs_border_box(block):
            block.setdefault("baseStyles", {})["boxSizing"] = "border-box"
        return block

    # Compact icon shorthand
    if node.get("icon"):
        icon_name = str(node["icon"]).strip()
        raw_size = node.get("size") or "24px"
        size = f"{int(raw_size)}px" if re.match(r"^\d+$", str(raw_size)) else str(raw_size)
        style = normalize_styles(node.get("style"))
        base = {**ICON_STYLE_DEFAULTS, "width": size, "height": size, **style}
        std, cust = split_attributes(node.get("attrs"))
        cust["data-lucide"] = icon_name
        block: dict[str, Any] = {
            "blockId": str(node["ref"]) if node.get("ref") else new_block_id(),
            "element": "svg",
            "blockName": node.get("name") or f"Icon: {icon_name}",
            "baseStyles": base,
            "customAttributes": cust,
            "children": [],
        }
        if std:
            block["attributes"] = std
        if mob := normalize_styles(node.get("m_style")):
            block["mobileStyles"] = mob
        if tab := normalize_styles(node.get("t_style")):
            block["tabletStyles"] = tab
        if isinstance(node.get("classes"), list) and node["classes"]:
            block["classes"] = list(node["classes"])
        return block

    # Standard compact node
    block_id = "root" if is_root else (str(node["ref"]) if node.get("ref") else new_block_id())
    block = {
        "blockId": block_id,
        "element": str(node.get("el") or "div").strip(),
    }
    if node.get("name"):
        block["blockName"] = str(node["name"])
    if is_root:
        block["originalElement"] = "body"

    if base := normalize_styles(node.get("style")):
        block["baseStyles"] = base
    if tab := normalize_styles(node.get("t_style")):
        block["tabletStyles"] = tab
    if mob := normalize_styles(node.get("m_style")):
        block["mobileStyles"] = mob

    std, cust = split_attributes(node.get("attrs"))
    if std:
        block["attributes"] = std
    if cust:
        block["customAttributes"] = cust

    if isinstance(node.get("classes"), list) and node["classes"]:
        block["classes"] = [str(c) for c in node["classes"]]
    if node.get("text") is not None:
        block["innerHTML"] = str(node["text"])
    if node.get("component"):
        block["extendedFromComponent"] = str(node["component"])

    raw_children = node.get("c") if "c" in node else node.get("children")
    block["children"] = (
        [expand_node(c) for c in raw_children if isinstance(c, dict)]
        if isinstance(raw_children, list)
        else []
    )

    if needs_border_box(block):
        block.setdefault("baseStyles", {})["boxSizing"] = "border-box"

    return block


def make_empty_root(base_styles: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create a canonical empty Frappe Builder root block."""
    styles = normalize_styles(base_styles) if base_styles else {
        "display": "flex",
        "flexDirection": "column",
        "minHeight": "100vh",
        "width": "100%",
    }
    return {
        "blockId": "root",
        "element": "div",
        "originalElement": "body",
        "baseStyles": styles,
        "children": [],
    }
