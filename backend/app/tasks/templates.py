"""Task templates: saved name/description/goal/goals/timeout used to prefill the New task form."""
import json
from typing import Any

import asyncpg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.db.pool import get_pool

router = APIRouter(prefix="/api/templates", tags=["templates"])


class TemplateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field("", max_length=50000)
    goal: str = Field(..., min_length=1, max_length=20000)
    goals: list[str] = []
    timeout_seconds: int = Field(0, ge=0)


class TemplatePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=50000)
    goal: str | None = Field(None, min_length=1, max_length=20000)
    goals: list[str] | None = None
    timeout_seconds: int | None = Field(None, ge=0)


def _dto(r: Any) -> dict:
    goals = r["goals"]
    if isinstance(goals, str):
        goals = json.loads(goals)
    return {"id": str(r["id"]), "name": r["name"], "description": r["description"], "goal": r["goal"],
            "goals": goals or [], "timeout_seconds": r["timeout_seconds"],
            "created_at": r["created_at"].isoformat(), "updated_at": r["updated_at"].isoformat()}


def _clean(goals: list[str]) -> list[str]:
    return [g.strip() for g in goals if g and g.strip()]


@router.get("")
async def list_templates() -> dict:
    rows = await (await get_pool()).fetch("SELECT * FROM task_templates ORDER BY lower(name)")
    return {"templates": [_dto(r) for r in rows]}


@router.post("", status_code=201)
async def create_template(body: TemplateIn) -> dict:
    if not body.goal.strip():
        raise HTTPException(400, "goal is required")
    try:
        r = await (await get_pool()).fetchrow(
            "INSERT INTO task_templates (name, description, goal, goals, timeout_seconds) "
            "VALUES ($1,$2,$3,$4::jsonb,$5) RETURNING *",
            body.name.strip(), body.description, body.goal.strip(), json.dumps(_clean(body.goals)), body.timeout_seconds)
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, f"a template named '{body.name.strip()}' already exists") from None
    return _dto(r)


@router.patch("/{template_id}")
async def update_template(template_id: int, body: TemplatePatch) -> dict:
    p = body.model_dump(exclude_unset=True)
    if "goals" in p and p["goals"] is not None:
        p["goals"] = json.dumps(_clean(p["goals"]))
    sets, vals = [], []
    for col in ("name", "description", "goal", "goals", "timeout_seconds"):
        if p.get(col) is not None:
            vals.append(p[col].strip() if col in ("name", "goal") else p[col])
            sets.append(f"{col}=${len(vals)}" + ("::jsonb" if col == "goals" else ""))
    vals.append(template_id)
    sql = (f"UPDATE task_templates SET {', '.join(sets)}, updated_at=now() WHERE id=${len(vals)} RETURNING *"
           if sets else f"SELECT * FROM task_templates WHERE id=${len(vals)}")
    try:
        r = await (await get_pool()).fetchrow(sql, *vals)
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "a template with that name already exists") from None
    if r is None:
        raise HTTPException(404, "template not found")
    return _dto(r)


@router.delete("/{template_id}")
async def delete_template(template_id: int) -> dict:
    r = await (await get_pool()).fetchval("DELETE FROM task_templates WHERE id=$1 RETURNING id", template_id)
    if r is None:
        raise HTTPException(404, "template not found")
    return {"ok": True}
