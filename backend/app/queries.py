"""Curated `/assets`, `/findings`, `/overview` and `/evidence` read routes."""

import datetime
import json
from pathlib import Path
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import Engine

from app.constants import DISCOVERY_DATES, ENVIRONMENTS, SEVERITIES
from app.deadlines import deadline_columns, with_policy
from app.documents import curated_reader, get_engine, page_bounds
from app.errors import ApiError
from app.models import (
    Asset,
    AssetNetwork,
    Document,
    Finding,
    PolicyRule,
    SourceFragment,
)
from app.schemas import Evidence, FindingList
from app.seed import curated_workspace_id
from app.settings import Settings

router = APIRouter(prefix="/api/v1", dependencies=[Depends(curated_reader)])
Hostname = Query(None, min_length=1, max_length=253)
AsOf = Query(None, ge=DISCOVERY_DATES[0], le=DISCOVERY_DATES[1])
Environment = Literal[ENVIRONMENTS]
SEVERITY_RANK = sa.case(
    {s: i for i, s in enumerate(SEVERITIES)}, value=Finding.severity
)


def effective_as_of(settings: Settings) -> datetime.date:
    """Fixture manifest date with demo fixtures, else the server UTC date."""
    if not settings.demo_fixtures_enabled:
        return datetime.datetime.now(datetime.UTC).date()
    try:
        manifest = json.loads(
            (Path(settings.fixtures_path) / "manifest.json").read_text()
        )
        return datetime.date.fromisoformat(manifest["as_of"])
    except (OSError, ValueError, KeyError):
        raise ApiError(503, "unavailable", "Fixture manifest is unreadable") from None


def network_dto(row) -> dict | None:
    if row.segment is None:
        return None
    return {"segment": row.segment, "externally_accessible": row.externally_accessible}


def with_network(query):
    return query.outerjoin(
        AssetNetwork,
        sa.and_(
            AssetNetwork.workspace_id == Asset.workspace_id,
            AssetNetwork.asset_id == Asset.id,
        ),
    )


def paged(engine: Engine, query, columns, limit: int, offset: int):
    """Rows for one page and the unpaged total."""
    with engine.connect() as connection:
        total = connection.execute(
            sa.select(sa.func.count()).select_from(query.subquery())
        ).scalar_one()
        rows = connection.execute(
            query.add_columns(*columns).limit(limit).offset(offset)
        ).all()
    return rows, total


@router.get("/assets")
def list_assets(
    request: Request,
    environment: Environment | None = None,
    hostname: str | None = Hostname,
    limit: int | None = None,
    offset: int = 0,
    engine: Engine = Depends(get_engine),
) -> dict:
    limit, offset = page_bounds(request.app.state.settings, limit, offset)
    where = [Asset.workspace_id == curated_workspace_id(engine)]
    if environment:
        where.append(Asset.environment == environment)
    if hostname:
        where.append(Asset.hostname == hostname.strip().upper())
    query = with_network(sa.select(Asset.id).where(*where)).order_by(
        Asset.hostname, Asset.id
    )
    columns = (
        Asset.hostname,
        Asset.environment,
        Asset.owner,
        Asset.os,
        Asset.source_fragment_id.label("source"),
        AssetNetwork.segment,
        AssetNetwork.externally_accessible,
        AssetNetwork.source_fragment_id.label("network_source"),
    )
    rows, total = paged(engine, query, columns, limit, offset)
    items = [
        {
            "id": str(r.id),
            "hostname": r.hostname,
            "environment": r.environment,
            "owner": r.owner,
            "os": r.os,
            "network": network_dto(r),
            "sources": {
                "asset": str(r.source),
                "network": r.network_source and str(r.network_source),
            },
        }
        for r in rows
    ]
    return {"items": items, "total": total}


def findings_query(
    workspace_id: UUID,
    as_of: datetime.date,
    status: str,
    severity: str | None = None,
    environment: str | None = None,
    hostname: str | None = None,
    overdue: bool | None = None,
):
    """Findings with asset, network, policy and deadline columns, filtered.
    Shared by the list and the overview so both use the same predicates."""
    due_on, days, is_overdue = deadline_columns(as_of)
    where = [Finding.workspace_id == workspace_id, Finding.discovered_on <= as_of]
    for column, value in (
        (Finding.status, None if status == "all" else status),
        (Finding.severity, severity),
        (Asset.environment, environment),
        (Asset.hostname, hostname and hostname.strip().upper()),
        (is_overdue, overdue),
    ):
        if value is not None:
            where.append(column == value)
    query = with_network(
        with_policy(sa.select(Finding.id).join(Asset, Finding.asset_id == Asset.id))
    ).where(*where)
    return query, (due_on, days, is_overdue)


@router.get("/findings", response_model=FindingList)
def list_findings(
    request: Request,
    severity: Literal[SEVERITIES] | None = None,
    environment: Environment | None = None,
    asset: str | None = Query(None, min_length=1, max_length=253),
    status: Literal["open", "resolved", "all"] = "open",
    overdue: bool | None = None,
    as_of: datetime.date | None = AsOf,
    limit: int | None = None,
    offset: int = 0,
    engine: Engine = Depends(get_engine),
) -> dict:
    settings = request.app.state.settings
    limit, offset = page_bounds(settings, limit, offset)
    as_of = as_of or effective_as_of(settings)
    query, (due_on, days, is_overdue) = findings_query(
        curated_workspace_id(engine),
        as_of,
        status,
        severity,
        environment,
        asset,
        overdue,
    )
    query = query.order_by(SEVERITY_RANK, Finding.discovered_on, Finding.id)
    columns = (
        Finding.finding_code,
        Finding.title,
        Finding.severity,
        Finding.discovered_on,
        Finding.status,
        Finding.source_fragment_id.label("source"),
        Asset.id.label("asset_id"),
        Asset.hostname,
        Asset.environment,
        Asset.source_fragment_id.label("asset_source"),
        AssetNetwork.segment,
        AssetNetwork.externally_accessible,
        AssetNetwork.source_fragment_id.label("network_source"),
        PolicyRule.remediation_days,
        PolicyRule.source_fragment_id.label("policy_source"),
        due_on.label("due_on"),
        days.label("days_overdue"),
        is_overdue.label("overdue"),
    )
    rows, total = paged(engine, query, columns, limit, offset)
    items = [
        {
            "id": str(r.id),
            "finding_code": r.finding_code,
            "title": r.title,
            "severity": r.severity,
            "status": r.status,
            "discovered_on": r.discovered_on.isoformat(),
            "asset": {
                "id": str(r.asset_id),
                "hostname": r.hostname,
                "environment": r.environment,
            },
            "network": network_dto(r),
            "policy_days": r.remediation_days,
            "due_on": r.due_on and r.due_on.isoformat(),
            "days_overdue": r.days_overdue,
            "overdue": r.overdue,
            "sources": {
                "finding": str(r.source),
                "asset": str(r.asset_source),
                "network": r.network_source and str(r.network_source),
                "policy": r.policy_source and str(r.policy_source),
            },
        }
        for r in rows
    ]
    return {"items": items, "total": total, "as_of": as_of.isoformat()}


@router.get("/overview")
def get_overview(
    request: Request,
    as_of: datetime.date | None = AsOf,
    engine: Engine = Depends(get_engine),
) -> dict:
    as_of = as_of or effective_as_of(request.app.state.settings)
    workspace_id = curated_workspace_id(engine)
    query, (due_on, _, is_overdue) = findings_query(workspace_id, as_of, "open")
    counts = query.with_only_columns(
        Finding.severity,
        sa.func.count().label("open"),
        sa.func.count().filter(is_overdue.is_(True)).label("overdue"),
        sa.func.count().filter(due_on.is_(None)).label("unknown"),
    ).group_by(Finding.severity)
    with engine.connect() as connection:
        by_severity = {r.severity: r for r in connection.execute(counts)}
        assets = connection.execute(
            sa.select(sa.func.count()).where(Asset.workspace_id == workspace_id)
        ).scalar_one()
    return {
        "as_of": as_of.isoformat(),
        "total_assets": assets,
        "open_findings": sum(r.open for r in by_severity.values()),
        "open_critical": by_severity["critical"].open
        if "critical" in by_severity
        else 0,
        "overdue_findings": sum(r.overdue for r in by_severity.values()),
        "open_unknown_policy": sum(r.unknown for r in by_severity.values()),
        "severity_distribution": {
            s: by_severity[s].open if s in by_severity else 0 for s in SEVERITIES
        },
    }


def evidence_body(row) -> dict:
    return {
        "id": str(row.id),
        "kind": row.kind,
        "locator": row.locator,
        "content": row.content,
        "document": {
            "id": str(row.document_id),
            "filename": row.filename,
            "document_kind": row.document_kind,
        },
    }


@router.get("/evidence/{fragment_id}", response_model=Evidence)
def get_evidence(fragment_id: UUID, engine: Engine = Depends(get_engine)) -> dict:
    """A ready curated fragment with its document, else 404."""
    query = (
        sa.select(SourceFragment, Document.filename)
        .join(Document, SourceFragment.document_id == Document.id)
        .where(
            SourceFragment.id == fragment_id,
            Document.workspace_kind == "curated",
            Document.status == "ready",
        )
    )
    with engine.connect() as connection:
        row = connection.execute(query).first()
    if not row:
        raise ApiError(404, "not_found", "Evidence not found")
    return evidence_body(row)
