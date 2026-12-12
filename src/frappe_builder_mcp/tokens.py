"""shadcn/ui CSS variables <-> Frappe Builder Token mapping."""

from __future__ import annotations

import re
from typing import Any

from .errors import ValidationError

TOKEN_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
VALID_TOKEN_TYPES: frozenset[str] = frozenset({"Color", "Dimension", "Font"})

# Heuristic defaults so callers can pass shorthand dicts like {"primary": {"value": "...", "dark": "..."}}
FONT_KEYS: frozenset[str] = frozenset({"font-sans", "font-display", "font-mono", "font-serif"})
DIMENSION_HINTS: tuple[str, ...] = ("radius", "spacing", "gap", "size", "width", "height")


def normalize_token_key(raw_key: str, *, namespace: str = "") -> str:
    """Normalize `--primary` or `primary` into a clean Builder Token name."""
    key = raw_key.strip().removeprefix("--")
    prefix = namespace.strip()
    if prefix and not key.startswith(prefix):
        key = f"{prefix}{key}"
    if not key or not TOKEN_NAME_RE.match(key):
        raise ValidationError(
            f"Invalid token key {raw_key!r}: use letters, digits, hyphens, or underscores."
        )
    return key


def infer_token_type(key: str, explicit_type: str | None = None) -> str:
    if explicit_type:
        if explicit_type not in VALID_TOKEN_TYPES:
            raise ValidationError(
                f"Invalid Builder Token type {explicit_type!r}. "
                f"Must be one of {sorted(VALID_TOKEN_TYPES)}."
            )
        return explicit_type

    lower = key.lower()
    if lower in FONT_KEYS or lower.startswith("font-"):
        return "Font"
    if any(hint in lower for hint in DIMENSION_HINTS):
        return "Dimension"
    return "Color"


def normalize_token_spec(
    raw_key: str,
    raw_val: str | dict[str, Any],
    *,
    namespace: str = "",
    default_group: str = "shadcn-theme",
) -> dict[str, Any]:
    """Normalize a single token input into a Frappe `Builder Token` document payload."""
    base_key = normalize_token_key(raw_key, namespace="")
    name = normalize_token_key(raw_key, namespace=namespace)
    if isinstance(raw_val, str):
        token_type = infer_token_type(base_key)
        return {
            "name": name,
            "token_name": name,
            "type": token_type,
            "value": raw_val.strip(),
            "dark_value": None,
            "group": default_group,
        }

    if not isinstance(raw_val, dict) or not raw_val.get("value"):
        raise ValidationError(
            f"Token {raw_key!r} must be a string or an object with a non-empty 'value'."
        )

    token_type = infer_token_type(base_key, raw_val.get("type"))
    dark_val = raw_val.get("dark_value") if "dark_value" in raw_val else raw_val.get("dark")
    return {
        "name": name,
        "token_name": str(raw_val.get("token_name") or name),
        "type": token_type,
        "value": str(raw_val["value"]).strip(),
        "dark_value": str(dark_val).strip() if dark_val is not None and token_type == "Color" else None,
        "group": str(raw_val.get("group") or default_group),
    }


def tokens_to_css(tokens: list[dict[str, Any]]) -> str:
    """Render Builder Tokens into a shadcn-compatible `:root` + `.dark` CSS block."""
    light_lines: list[str] = []
    dark_lines: list[str] = []
    for tok in sorted(tokens, key=lambda item: str(item.get("token_name") or item.get("name") or "")):
        var_name = tok.get("token_name") or tok.get("name")
        value = tok.get("value")
        if not var_name or not value:
            continue
        light_lines.append(f"  --{var_name}: {value};")
        dark_val = tok.get("dark_value")
        if dark_val and dark_val != value:
            dark_lines.append(f"  --{var_name}: {dark_val};")

    out = ":root {\n" + "\n".join(light_lines) + "\n}\n"
    if dark_lines:
        out += "\n.dark {\n" + "\n".join(dark_lines) + "\n}\n"
    return out
