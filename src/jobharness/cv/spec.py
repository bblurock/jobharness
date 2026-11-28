"""TailorSpec: what the tailoring agent sends instead of LaTeX."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["keep", "trim", "rewrite", "merge"]


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode = Field(description="keep = source text verbatim; trim = delete words from ONE source, add none; "
                                   "rewrite = new wording of the sources; merge = combine several sources")
    sources: list[str] = Field(description="claim IDs this line is based on")
    text: str = Field("", description="the line as it should appear; may be empty for keep")


class EntrySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(description="experience entry slug from the inventory")
    bullets: list[Line] = Field(description="bullets in render order")


class TailorSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    headline: Line | None = Field(None, description="header tagline; omit to keep the track's")
    profile: Line | None = Field(None, description="profile paragraph; omit to keep the track's")
    entries: list[EntrySpec] = Field(default_factory=list,
                                     description="experience entries to change; entries not listed keep the master")
    projects_order: list[str] | None = Field(None, description="project slugs in order; omitted ones are dropped")
    skills: list[str] | None = Field(None, description="skills claim IDs in order; omitted ones are dropped")
    rationale: str = Field("", description="why these choices for this JD (shown to the owner, not rendered)")

    def lines(self) -> list[tuple[str, Line]]:
        """(line_id, line) for every written line."""
        out = []
        if self.headline:
            out.append(("headline", self.headline))
        if self.profile:
            out.append(("profile", self.profile))
        for e in self.entries:
            out += [(f"{e.slug}#{i}", b) for i, b in enumerate(e.bullets, 1)]
        return out


def json_schema() -> dict:
    """TailorSpec's JSON schema with $refs inlined (tool input schemas stay self-contained)."""
    schema = TailorSpec.model_json_schema()
    defs = schema.pop("$defs", {})

    def inline(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(defs[node["$ref"].split("/")[-1]])
            return {k: inline(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [inline(v) for v in node]
        return node

    out = inline(schema)
    assert isinstance(out, dict)
    return out
