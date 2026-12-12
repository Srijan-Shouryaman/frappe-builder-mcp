"""Unit tests for local state sync, manual-edit diffing, and conflict rejection."""

from pathlib import Path

import pytest

from frappe_builder_mcp.errors import ConflictError
from frappe_builder_mcp.sections import (
    add_section_to_tree,
    compute_section_hash,
    parse_page_tree,
    remove_section_from_tree,
)
from frappe_builder_mcp.sync import (
    SyncStateStore,
    assert_section_hash_matches,
    diff_page_against_state,
)


def test_pull_and_diff_detects_modified_added_and_removed_sections(tmp_path: Path):
    store = SyncStateStore(tmp_path / "state.json")
    tree = parse_page_tree(None)
    add_section_to_tree(
        tree,
        {"el": "section", "attrs": {"data-section-id": "hero"}, "c": [{"el": "h1", "text": "Old"}]},
    )
    add_section_to_tree(
        tree,
        {"el": "section", "attrs": {"data-section-id": "faq"}, "c": [{"el": "p", "text": "Q&A"}]},
    )

    first = diff_page_against_state("landing", tree, store, live_modified="2026-12-12 10:00:00")
    assert first["has_user_changes"] is False
    assert all(s["status"] == "initial_baseline" for s in first["sections"])

    # Simulate user editing hero, removing faq, and adding pricing in Builder UI
    tree.root["children"][0]["children"][0]["innerHTML"] = "Edited By Human"
    remove_section_from_tree(tree, "faq")
    add_section_to_tree(
        tree,
        {"el": "section", "attrs": {"data-section-id": "pricing"}, "c": [{"el": "h2", "text": "Plans"}]},
    )

    second = diff_page_against_state("landing", tree, store, live_modified="2026-12-12 10:05:00")
    assert second["has_user_changes"] is True
    by_id = {s["section_id"]: s for s in second["sections"]}
    assert by_id["hero"]["status"] == "modified_by_user"
    assert any(d["after"] == "Edited By Human" for d in by_id["hero"]["diff"])
    assert by_id["pricing"]["status"] == "added_by_user"
    assert by_id["faq"]["status"] == "removed_by_user"


def test_assert_section_hash_matches_raises_conflict_with_diff(tmp_path: Path):
    store = SyncStateStore(tmp_path / "state.json")
    tree = parse_page_tree(None)
    _, sec = add_section_to_tree(
        tree,
        {"el": "section", "attrs": {"data-section-id": "hero"}, "c": [{"el": "h1", "text": "V1"}]},
    )
    original_hash = compute_section_hash(sec)
    store.record_page_snapshot("landing", tree)

    # Human edits the heading
    sec["children"][0]["innerHTML"] = "Human Edit"

    with pytest.raises(ConflictError) as exc_info:
        assert_section_hash_matches("landing", sec, original_hash, store)

    details = exc_info.value.details
    assert details["section_id"] == "hero"
    assert details["expected_hash"] == original_hash
    assert details["live_hash"] != original_hash
    assert any(d.get("after") == "Human Edit" for d in details["diff"])
