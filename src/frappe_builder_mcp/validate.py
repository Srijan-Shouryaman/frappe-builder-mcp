"""Client-side guards ported from Frappe Builder before any write hits the server."""

from __future__ import annotations

import json
import re
from typing import Any

from .codec import get_merged_attrs
from .errors import ValidationError

FORBIDDEN_ELEMENTS: frozenset[str] = frozenset(
    {"style", "script", "link", "meta", "head", "title", "base", "noscript"}
)

MOUSTACHE_RE = re.compile(r"\{\{|\{%|\{#")

# Layout-thrashing properties prohibited inside data-gsap-opts animations
FORBIDDEN_GSAP_KEYS: frozenset[str] = frozenset(
    {"top", "left", "right", "bottom", "width", "height", "margin", "padding"}
)


def validate_block_tree(
    block: dict[str, Any],
    *,
    known_gsap_effects: set[str] | None = None,
    max_bytes: int | None = None,
) -> list[str]:
    """Validate a full or compact block tree and return a list of readable violations.

    Raises nothing directly unless callers invoke `assert_valid_block_tree`.
    """
    issues: list[str] = []

    if not isinstance(block, dict):
        return ["Block payload must be a JSON object."]

    if max_bytes is not None:
        encoded_size = len(json.dumps(block, separators=(",", ":")).encode("utf-8"))
        if encoded_size > max_bytes:
            issues.append(
                f"Section payload is {encoded_size} bytes, exceeding limit of {max_bytes} bytes."
            )

    def _walk(node: dict[str, Any], path: str) -> None:
        el = str(node.get("element") or node.get("el") or "").strip().lower()
        if el in FORBIDDEN_ELEMENTS:
            issues.append(
                f"{path}: forbidden element <{el}> is not allowed in the block tree "
                "(use Builder Client Script or page head_html instead)."
            )

        for text_key in ("innerHTML", "text"):
            val = node.get(text_key)
            if isinstance(val, str) and MOUSTACHE_RE.search(val):
                issues.append(
                    f"{path}.{text_key}: Jinja syntax '{{{{', '{{%', or '{{#' crashes "
                    "Frappe's published page renderer."
                )

        merged_attrs = (
            dict(node["attrs"])
            if isinstance(node.get("attrs"), dict) and "attributes" not in node
            else get_merged_attrs(node)
        )
        for attr_key, attr_val in merged_attrs.items():
            if isinstance(attr_val, str) and MOUSTACHE_RE.search(attr_val):
                issues.append(
                    f"{path}.attrs[{attr_key!r}]: Jinja/moustache syntax is forbidden."
                )

        gsap_id = merged_attrs.get("data-gsap")
        if gsap_id is not None:
            gsap_id_str = str(gsap_id).strip()
            if not gsap_id_str:
                issues.append(f"{path}: data-gsap attribute cannot be empty.")
            elif known_gsap_effects is not None and gsap_id_str not in known_gsap_effects:
                available = ", ".join(sorted(known_gsap_effects)) or "(none)"
                issues.append(
                    f"{path}: unknown data-gsap effect {gsap_id_str!r}. "
                    f"Available effects: {available}."
                )

        raw_opts = merged_attrs.get("data-gsap-opts")
        if raw_opts is not None:
            parsed_opts: Any = raw_opts
            if isinstance(raw_opts, str):
                try:
                    parsed_opts = json.loads(raw_opts)
                except json.JSONDecodeError as exc:
                    issues.append(f"{path}: data-gsap-opts is not valid JSON ({exc.msg}).")
                    parsed_opts = None
            if parsed_opts is not None:
                if not isinstance(parsed_opts, dict):
                    issues.append(f"{path}: data-gsap-opts must be a JSON object.")
                else:
                    bad_keys = sorted(set(parsed_opts.keys()) & FORBIDDEN_GSAP_KEYS)
                    if bad_keys:
                        issues.append(
                            f"{path}: data-gsap-opts contains layout-thrashing properties "
                            f"{bad_keys}; animate compositor properties only."
                        )

        children = node.get("children") if "children" in node else node.get("c")
        if isinstance(children, list):
            for idx, child in enumerate(children):
                if isinstance(child, dict):
                    _walk(child, f"{path}.c[{idx}]")

    _walk(block, "section")
    return issues


def assert_valid_block_tree(
    block: dict[str, Any],
    *,
    known_gsap_effects: set[str] | None = None,
    max_bytes: int | None = None,
) -> None:
    """Raise ValidationError if any guard fails."""
    issues = validate_block_tree(
        block,
        known_gsap_effects=known_gsap_effects,
        max_bytes=max_bytes,
    )
    if issues:
        raise ValidationError(
            "Block validation failed:\n- " + "\n- ".join(issues),
            details={"issues": issues},
        )
