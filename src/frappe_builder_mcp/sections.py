"""Section model, stable section IDs, canonical hashing, and tree operations.

A *section* is a direct child of the Frappe Builder page root (`blockId == "root"`).
Stable section identity lives in `customAttributes["data-section-id"]` with fallback
to `blockId` for hand-built pages.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from .codec import (
    compress_block,
    expand_node,
    get_merged_attrs,
    make_empty_root,
    merge_attributes,
    merge_styles,
    new_block_id,
)
from .errors import NotFoundError, ValidationError

SLUG_RE = re.compile(r"[^a-z0-9]+")

# Keys ignored when computing canonical section hashes so editor-regenerated
# blockIds never trigger false manual-edit conflicts.
VOLATILE_HASH_KEYS: frozenset[str] = frozenset({"blockId", "ref"})


@dataclass
class PageTree:
    """Normalized page root block along with serialization shape metadata."""

    root: dict[str, Any]
    as_list: bool = False

    def serialize(self) -> str:
        payload: Any = [self.root] if self.as_list else self.root
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def parse_page_tree(raw_blocks: str | list[Any] | dict[str, Any] | None) -> PageTree:
    """Parse `draft_blocks` or `blocks` from Frappe into a normalized PageTree."""
    if raw_blocks is None or raw_blocks == "":
        return PageTree(root=make_empty_root(), as_list=False)

    data: Any = raw_blocks
    if isinstance(raw_blocks, str):
        stripped = raw_blocks.strip()
        if not stripped or stripped == "[]":
            return PageTree(root=make_empty_root(), as_list=False)
        data = json.loads(stripped)

    if isinstance(data, list):
        if not data:
            return PageTree(root=make_empty_root(), as_list=False)
        first = data[0]
        if isinstance(first, dict) and (
            first.get("blockId") == "root"
            or first.get("originalElement") == "body"
            or first.get("element") == "body"
        ):
            root = copy.deepcopy(first)
            root.setdefault("children", [])
            return PageTree(root=root, as_list=True)
        # Fallback: list of top-level sections without an explicit root wrapper
        root = make_empty_root()
        root["children"] = [copy.deepcopy(item) for item in data if isinstance(item, dict)]
        return PageTree(root=root, as_list=True)

    if isinstance(data, dict):
        root = copy.deepcopy(data)
        root.setdefault("blockId", "root")
        root.setdefault("element", "div")
        root.setdefault("children", [])
        return PageTree(root=root, as_list=False)

    return PageTree(root=make_empty_root(), as_list=False)


def slugify_section_id(raw: str) -> str:
    slug = SLUG_RE.sub("-", raw.strip().lower()).strip("-")
    return slug or "section"


def get_section_id(block: dict[str, Any]) -> str:
    """Return a section's stable ID (`data-section-id`), falling back to `blockId`."""
    attrs = get_merged_attrs(block)
    sid = attrs.get("data-section-id")
    if isinstance(sid, str) and sid.strip():
        return sid.strip()
    return str(block.get("blockId") or "")


def ensure_section_id(
    block: dict[str, Any],
    *,
    existing_ids: set[str],
    preferred_id: str | None = None,
) -> str:
    """Ensure a section carries a unique `customAttributes['data-section-id']`."""
    attrs = get_merged_attrs(block)
    candidate = (
        preferred_id
        or (str(attrs["data-section-id"]).strip() if attrs.get("data-section-id") else "")
        or (str(block["blockName"]).strip() if block.get("blockName") else "")
        or str(block.get("element") or "section")
    )
    base = slugify_section_id(candidate)
    sid = base
    counter = 2
    while sid in existing_ids:
        sid = f"{base}-{counter}"
        counter += 1
    merge_attributes(block, {"data-section-id": sid})
    return sid


def _strip_volatile(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_volatile(v)
            for k, v in obj.items()
            if k not in VOLATILE_HASH_KEYS and v is not None and v != {} and v != []
        }
    if isinstance(obj, list):
        return [_strip_volatile(item) for item in obj]
    return obj


def compute_section_hash(block: dict[str, Any]) -> str:
    """Compute deterministic short sha256 hash of a section ignoring volatile IDs."""
    canonical = _strip_volatile(block)
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def walk_blocks(node: dict[str, Any]):
    """Yield every block dict in pre-order traversal."""
    yield node
    for child in node.get("children") or []:
        if isinstance(child, dict):
            yield from walk_blocks(child)


def collect_section_metadata(block: dict[str, Any]) -> dict[str, Any]:
    """Build a compact outline entry for `list_sections`."""
    shadcn_tags: list[str] = []
    gsap_effects: list[str] = []
    block_count = 0

    for node in walk_blocks(block):
        block_count += 1
        attrs = get_merged_attrs(node)
        if ui := attrs.get("data-shadcn"):
            val = str(ui).strip()
            if val and val not in shadcn_tags:
                shadcn_tags.append(val)
        if fx := attrs.get("data-gsap"):
            val = str(fx).strip()
            if val and val not in gsap_effects:
                gsap_effects.append(val)

    return {
        "section_id": get_section_id(block),
        "ref": block.get("blockId"),
        "el": block.get("element") or "div",
        "name": block.get("blockName") or "",
        "shadcn": shadcn_tags,
        "gsap": gsap_effects,
        "block_count": block_count,
        "hash": compute_section_hash(block),
    }


def list_section_outlines(tree: PageTree) -> list[dict[str, Any]]:
    children = tree.root.get("children") or []
    return [
        {"index": idx, **collect_section_metadata(sec)}
        for idx, sec in enumerate(children)
        if isinstance(sec, dict)
    ]


def find_section(tree: PageTree, section_id: str) -> tuple[int, dict[str, Any]]:
    """Locate a top-level section by `data-section-id` or `blockId`."""
    children = tree.root.get("children") or []
    for idx, child in enumerate(children):
        if not isinstance(child, dict):
            continue
        if get_section_id(child) == section_id or child.get("blockId") == section_id:
            return idx, child
    raise NotFoundError(
        f"Section {section_id!r} not found in page.",
        details={"available_sections": [get_section_id(c) for c in children if isinstance(c, dict)]},
    )


def find_block_in_tree(
    tree: PageTree, ref: str
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Locate any block by `blockId` and return `(owning_section_or_None, block)`."""
    if tree.root.get("blockId") == ref:
        return None, tree.root
    for section in tree.root.get("children") or []:
        if not isinstance(section, dict):
            continue
        for node in walk_blocks(section):
            if node.get("blockId") == ref:
                return section, node
    raise NotFoundError(f"Block ref {ref!r} not found in page.")


def add_section_to_tree(
    tree: PageTree,
    section_node: dict[str, Any],
    *,
    index: int | None = None,
    section_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Expand and insert a new section into `tree.root.children`."""
    children = tree.root.setdefault("children", [])
    existing_ids = {get_section_id(c) for c in children if isinstance(c, dict)}
    expanded = expand_node(section_node, is_root=False)
    assigned_id = ensure_section_id(expanded, existing_ids=existing_ids, preferred_id=section_id)

    if index is None:
        children.append(expanded)
    else:
        bounded = max(0, min(index, len(children)))
        children.insert(bounded, expanded)
    return assigned_id, expanded


def replace_section_in_tree(
    tree: PageTree,
    section_id: str,
    section_node: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Replace an existing section in place while preserving its `data-section-id`."""
    idx, existing = find_section(tree, section_id)
    stable_id = get_section_id(existing)
    expanded = expand_node(section_node, is_root=False)
    attrs = get_merged_attrs(expanded)
    if not attrs.get("data-section-id"):
        merge_attributes(expanded, {"data-section-id": stable_id})
    new_id = get_section_id(expanded)
    # Prevent colliding with a different section's ID
    other_ids = {
        get_section_id(c)
        for i, c in enumerate(tree.root["children"])
        if i != idx and isinstance(c, dict)
    }
    if new_id in other_ids:
        raise ValidationError(
            f"Section ID {new_id!r} already exists on another section in this page."
        )
    tree.root["children"][idx] = expanded
    return new_id, expanded


def move_section_in_tree(tree: PageTree, section_id: str, new_index: int) -> int:
    """Move a top-level section to `new_index` (clamped to valid bounds)."""
    idx, sec = find_section(tree, section_id)
    children = tree.root["children"]
    children.pop(idx)
    bounded = max(0, min(new_index, len(children)))
    children.insert(bounded, sec)
    return bounded


def remove_section_from_tree(tree: PageTree, section_id: str) -> dict[str, Any]:
    """Remove a top-level section by ID and return the removed block."""
    idx, _ = find_section(tree, section_id)
    return tree.root["children"].pop(idx)


def _reassign_block_ids(block: dict[str, Any]) -> None:
    block["blockId"] = new_block_id()
    for child in block.get("children") or []:
        if isinstance(child, dict):
            _reassign_block_ids(child)


def duplicate_section_in_tree(
    tree: PageTree,
    section_id: str,
    *,
    new_section_id: str | None = None,
    index: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Clone a section with fresh `blockId`s and a unique `data-section-id`."""
    src_idx, src = find_section(tree, section_id)
    children = tree.root["children"]
    existing_ids = {get_section_id(c) for c in children if isinstance(c, dict)}
    cloned = copy.deepcopy(src)
    _reassign_block_ids(cloned)
    # Strip source data-section-id so ensure_section_id mints a fresh unique slug
    merge_attributes(cloned, {"data-section-id": None})
    preferred = new_section_id or f"{get_section_id(src)}-copy"
    assigned_id = ensure_section_id(cloned, existing_ids=existing_ids, preferred_id=preferred)

    insert_at = (src_idx + 1) if index is None else max(0, min(index, len(children)))
    children.insert(insert_at, cloned)
    return assigned_id, cloned


def patch_block_fields(
    block: dict[str, Any],
    *,
    style: dict[str, Any] | None = None,
    m_style: dict[str, Any] | None = None,
    t_style: dict[str, Any] | None = None,
    attrs: dict[str, Any] | None = None,
    text: str | None = None,
    classes: list[str] | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Apply a surgical field patch onto a block in place."""
    merge_styles(block, style=style, m_style=m_style, t_style=t_style)
    if attrs is not None:
        merge_attributes(block, attrs)
    if text is not None:
        block["innerHTML"] = text
    if classes is not None:
        block["classes"] = list(classes)
    if name is not None:
        block["blockName"] = name
    return block


def collect_page_gsap_usages(tree: PageTree) -> list[dict[str, Any]]:
    """Collect every `[data-gsap]` occurrence across the page tree."""
    usages: list[dict[str, Any]] = []
    for section in tree.root.get("children") or []:
        if not isinstance(section, dict):
            continue
        sec_id = get_section_id(section)
        for node in walk_blocks(section):
            attrs = get_merged_attrs(node)
            fx = attrs.get("data-gsap")
            if not fx:
                continue
            raw_opts = attrs.get("data-gsap-opts")
            opts: dict[str, Any] = {}
            if isinstance(raw_opts, str) and raw_opts.strip():
                try:
                    parsed = json.loads(raw_opts)
                    if isinstance(parsed, dict):
                        opts = parsed
                except json.JSONDecodeError:
                    opts = {}
            elif isinstance(raw_opts, dict):
                opts = raw_opts
            usages.append(
                {
                    "section_id": sec_id,
                    "ref": node.get("blockId"),
                    "effect": str(fx).strip(),
                    "opts": opts,
                }
            )
    return usages


def section_to_compact(block: dict[str, Any]) -> dict[str, Any]:
    return compress_block(block)
