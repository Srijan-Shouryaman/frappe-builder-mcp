"""Pydantic Design IR models for Phase 2 Coder handoff and future canvas adapters."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ThemeTokenIR(BaseModel):
    name: str
    token_name: str
    type: str = "Color"
    value: str
    dark_value: str | None = None
    group: str | None = None
    css_var: str = ""
    shadcn_var: str = ""


class GsapEffectUsageIR(BaseModel):
    section_id: str
    ref: str | None = None
    effect: str
    opts: dict[str, Any] = Field(default_factory=dict)


class DesignSectionIR(BaseModel):
    section_id: str
    index: int
    name: str = ""
    el: str = "section"
    hash: str
    block_count: int
    shadcn_components: list[str] = Field(default_factory=list)
    gsap_effects: list[str] = Field(default_factory=list)
    tree: dict[str, Any]


class PageSeoIR(BaseModel):
    page_title: str | None = None
    meta_description: str | None = None
    canonical_url: str | None = None
    language: str | None = None
    disable_indexing: bool = False


class DesignPageIR(BaseModel):
    """Canvas-agnostic page export consumed by Phase 2 coding agents."""

    ir_version: str = "1.0"
    source_canvas: str = "frappe-builder"
    page_name: str
    route: str
    published: bool = False
    staging: bool = False
    modified: str | None = None
    seo: PageSeoIR
    theme_tokens: list[ThemeTokenIR] = Field(default_factory=list)
    theme_css: str = ""
    gsap_effects_used: list[str] = Field(default_factory=list)
    gsap_usages: list[GsapEffectUsageIR] = Field(default_factory=list)
    sections: list[DesignSectionIR] = Field(default_factory=list)
