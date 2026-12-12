"""Unit tests for section identity, canonical hashing, and tree operations."""

from frappe_builder_mcp.sections import (
    add_section_to_tree,
    collect_page_gsap_usages,
    compute_section_hash,
    duplicate_section_in_tree,
    find_block_in_tree,
    find_section,
    list_section_outlines,
    move_section_in_tree,
    parse_page_tree,
    patch_block_fields,
    remove_section_from_tree,
    replace_section_in_tree,
)


def test_hash_ignores_editor_regenerated_block_ids():
    tree = parse_page_tree(None)
    _, sec = add_section_to_tree(
        tree,
        {
            "el": "section",
            "name": "Hero",
            "c": [{"el": "h1", "text": "Launch Faster"}],
        },
    )
    h1 = compute_section_hash(sec)

    # Simulate Frappe Builder editor reassigning blockIds when opened
    sec["blockId"] = "newroot99"
    sec["children"][0]["blockId"] = "newchild1"
    h2 = compute_section_hash(sec)
    assert h1 == h2

    # Real content change MUST change hash
    sec["children"][0]["innerHTML"] = "Ship Twice as Fast"
    assert compute_section_hash(sec) != h1


def test_section_crud_move_duplicate_and_patch():
    tree = parse_page_tree(None)
    sid1, sec1 = add_section_to_tree(
        tree,
        {
            "el": "section",
            "name": "Hero",
            "attrs": {"data-gsap": "fade-up", "data-shadcn": "Button"},
            "c": [{"el": "h1", "text": "Welcome"}],
        },
    )
    sid2, _ = add_section_to_tree(
        tree,
        {"el": "section", "name": "Hero", "c": [{"el": "p", "text": "Second"}]},
    )
    assert sid1 == "hero"
    assert sid2 == "hero-2"  # automatic deduplication

    # Move second section to index 0
    assert move_section_in_tree(tree, "hero-2", 0) == 0
    assert [o["section_id"] for o in list_section_outlines(tree)] == ["hero-2", "hero"]

    # Duplicate hero
    dup_id, dup_block = duplicate_section_in_tree(tree, "hero")
    assert dup_id == "hero-copy"
    assert dup_block["blockId"] != sec1["blockId"]
    assert dup_block["children"][0]["blockId"] != sec1["children"][0]["blockId"]

    # Patch nested block by ref
    child_ref = sec1["children"][0]["blockId"]
    owner, target = find_block_in_tree(tree, child_ref)
    assert owner is sec1
    patch_block_fields(target, text="Updated Welcome", style={"font-size": 48})
    assert target["innerHTML"] == "Updated Welcome"
    assert target["baseStyles"]["fontSize"] == "48px"

    # Replace section preserves stable data-section-id even if omitted in input
    new_id, replaced = replace_section_in_tree(
        tree,
        "hero",
        {"el": "section", "name": "Hero v2", "c": [{"el": "h1", "text": "V2"}]},
    )
    assert new_id == "hero"
    assert replaced["customAttributes"]["data-section-id"] == "hero"

    # Remove section
    remove_section_from_tree(tree, "hero-copy")
    _, found = find_section(tree, "hero")
    assert found["blockName"] == "Hero v2"


def test_parse_page_tree_preserves_list_or_dict_shape_and_collects_gsap():
    tree = parse_page_tree(
        '[{"blockId":"root","element":"div","originalElement":"body","children":[]}]'
    )
    assert tree.as_list is True
    add_section_to_tree(
        tree,
        {
            "el": "section",
            "attrs": {
                "data-section-id": "showcase",
                "data-gsap": "parallax-y",
                "data-gsap-opts": '{"speed": -80}',
            },
        },
    )
    usages = collect_page_gsap_usages(tree)
    assert len(usages) == 1
    assert usages[0]["effect"] == "parallax-y"
    assert usages[0]["opts"] == {"speed": -80}
    assert tree.serialize().startswith("[")
