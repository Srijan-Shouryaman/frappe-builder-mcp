"""Unit tests for ported Frappe Builder block validation guards."""

import pytest

from frappe_builder_mcp.codec import expand_node
from frappe_builder_mcp.errors import ValidationError
from frappe_builder_mcp.validate import assert_valid_block_tree, validate_block_tree


def test_rejects_forbidden_elements():
    block = expand_node(
        {
            "el": "section",
            "c": [{"el": "script", "text": "alert(1)"}],
        }
    )
    issues = validate_block_tree(block)
    assert any("forbidden element <script>" in i for i in issues)


def test_rejects_jinja_moustache_in_text_and_attributes():
    block = expand_node(
        {
            "el": "section",
            "attrs": {"data-label": "{% if x %}bad{% endif %}"},
            "c": [{"el": "h1", "text": "Hello {{ user.name }}"}],
        }
    )
    issues = validate_block_tree(block)
    assert len(issues) == 2


def test_validates_known_gsap_effect_ids_and_options():
    known = {"fade-up", "parallax-y"}

    bad_id = expand_node({"el": "section", "attrs": {"data-gsap": "unknown-fx"}})
    assert any("unknown data-gsap effect" in i for i in validate_block_tree(bad_id, known_gsap_effects=known))

    bad_json = expand_node(
        {"el": "section", "attrs": {"data-gsap": "fade-up", "data-gsap-opts": "{bad"}}
    )
    assert any("not valid JSON" in i for i in validate_block_tree(bad_json, known_gsap_effects=known))

    layout_thrash = expand_node(
        {
            "el": "section",
            "attrs": {
                "data-gsap": "fade-up",
                "data-gsap-opts": '{"top": 20, "width": 100}',
            },
        }
    )
    assert any(
        "layout-thrashing" in i
        for i in validate_block_tree(layout_thrash, known_gsap_effects=known)
    )

    good = expand_node(
        {
            "el": "section",
            "attrs": {"data-gsap": "fade-up", "data-gsap-opts": '{"y": 40, "duration": 0.6}'},
        }
    )
    assert validate_block_tree(good, known_gsap_effects=known) == []


def test_rejects_oversized_section_payload():
    big = expand_node({"el": "section", "text": "x" * 2048})
    with pytest.raises(ValidationError):
        assert_valid_block_tree(big, max_bytes=256)
