"""Public `/demo/examples`: facts computed now, recorded text only while verified."""

import json
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request
from sqlalchemy import Engine

from app.constants import DEMO_EXAMPLES
from app.documents import curated_reader, get_engine
from app.models import Asset, Finding, SourceFragment
from app.queries import SEVERITY_RANK, effective_as_of, findings_query
from app.schemas import DemoExampleList
from app.seed import curated_workspace_id, verify_fixtures

router = APIRouter(prefix="/api/v1/demo", dependencies=[Depends(curated_reader)])


@router.get("/examples", response_model=DemoExampleList)
def list_examples(request: Request, engine: Engine = Depends(get_engine)) -> dict:
    """Examples whose pinned fixture hash and result set still match, else none.

    No model is called. A stale or missing fixture drops the example, never its text.
    """
    settings = request.app.state.settings
    if not settings.demo_fixtures_enabled or verify_fixtures(engine, settings):
        return {"items": [], "total": 0}
    files = json.loads((Path(settings.fixtures_path) / "manifest.json").read_text())
    hashes = {f["path"]: f["sha256"] for f in files["files"]}
    as_of = effective_as_of(settings)
    workspace_id = curated_workspace_id(engine)
    items = []
    for example in DEMO_EXAMPLES:
        if hashes.get(example["fixture"]) != example["sha256"]:
            continue
        query, (due_on, days, _) = findings_query(
            workspace_id, as_of, "open", **example["filters"]
        )
        with engine.connect() as connection:
            rows = connection.execute(
                query.add_columns(
                    Finding.finding_code,
                    Finding.title,
                    Finding.severity,
                    Asset.hostname,
                    due_on.label("due_on"),
                    days.label("days_overdue"),
                    Finding.source_fragment_id.label("source"),
                    sa.select(SourceFragment.locator)
                    .where(SourceFragment.id == Finding.source_fragment_id)
                    .scalar_subquery()
                    .label("locator"),
                ).order_by(SEVERITY_RANK, Finding.discovered_on, Finding.id)
            ).all()
        if tuple(sorted(r.finding_code for r in rows)) != example["finding_codes"]:
            continue
        items.append(
            {
                "id": example["id"],
                "question": example["question"],
                "filters": example["filters"],
                "as_of": as_of.isoformat(),
                "fixture": {"path": example["fixture"], "sha256": example["sha256"]},
                "facts": [
                    {
                        "finding_code": r.finding_code,
                        "title": r.title,
                        "severity": r.severity,
                        "hostname": r.hostname,
                        "due_on": r.due_on and r.due_on.isoformat(),
                        "days_overdue": r.days_overdue,
                        "source": str(r.source),
                        "locator": r.locator,
                    }
                    for r in rows
                ],
                "recorded_example": {
                    "label": "Recorded example, not a live answer",
                    "text": example["explanation"],
                },
            }
        )
    return {"items": items, "total": len(items)}
