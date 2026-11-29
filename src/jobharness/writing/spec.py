"""WritingSpec: what the writer agent sends. Paragraphs with roles and cited sources."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["experience", "company", "motivation", "plan", "closing"]


class Para(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role = Field(description="experience = past work (cite m:/f: only); company = about the employer "
                                   "(cite c:/j:); motivation / plan = why and what you'd do (u: allowed); closing")
    text: str = Field(description="the paragraph, plain text, no markdown")
    sources: list[str] = Field(description="claim IDs this paragraph rests on")


class Letter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paragraphs: list[Para] = Field(description="body paragraphs only; greeting and sign-off are added by code")


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_id: str = Field(description="the form field's id")
    paragraphs: list[Para]


class WritingSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    letter: Letter
    answers: list[Answer] = Field(default_factory=list, description="one per free-text form field you answer")
    rationale: str = Field("", description="for the candidate: what you emphasised and why (not sent)")

    def lines(self) -> list[tuple[str, Para]]:
        out = [(f"letter#{i}", p) for i, p in enumerate(self.letter.paragraphs, 1)]
        for a in self.answers:
            out += [(f"answer:{a.field_id}#{i}", p) for i, p in enumerate(a.paragraphs, 1)]
        return out


def json_schema() -> dict:
    schema = WritingSpec.model_json_schema()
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
