"""采样点位 v2 坐标接口：迁移、现场测绘、回执、任务/到点/派船与水质复核。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import point_coordinates as pc
from app.services import point_tasks as pt
from app.store import store

router = APIRouter(prefix="/api/v2", tags=["采样点位 v2"])


class V2Payload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


def _ok(entry: Any, message: str) -> dict[str, Any]:
    return {"ok": True, "message": message, "entry": entry}


def _fail(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message, "entry": None}


# ============================================================
# v2 点位详情 / 登记
# ============================================================

@router.get("/sample-points")
def list_points() -> dict[str, Any]:
    pc.ensure_seeded()
    items = [pc.point_view(row) for row in store.rows(pc.MODULE)]
    return {"items": items, "total": len(items)}


@router.get("/sample-points/{point_id}")
def get_point(point_id: int) -> dict[str, Any]:
    row = pc._point_by_id(point_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    view = pc.point_view(row)
    view["迁移回执"] = pc.list_receipts(view["点位编号"])
    view["现场测绘"] = pc.list_surveys(point_id) or []
    view["旧页面详情"] = pc.legacy_detail(point_id)
    return view


@router.post("/sample-points")
def create_point(payload: V2Payload) -> dict[str, Any]:
    entry, error = pc.create_point(payload.values)
    return _fail(error) if entry is None else _ok(entry, "采样点位已按 v2 登记")


@router.get("/sample-points/{point_id}/identity")
def point_identity(point_id: int) -> dict[str, Any]:
    entry = pc.identity(point_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    return entry


@router.get("/sample-points/{point_id}/deployment-eligibility")
def point_eligibility(point_id: int) -> dict[str, Any]:
    entry = pc.deployment_eligibility(point_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    return entry


# ============================================================
# 旧页面兼容：读旧结构、写留存标签
# ============================================================

@router.get("/sample-points/{point_id}/legacy")
def get_legacy_detail(point_id: int) -> dict[str, Any]:
    entry = pc.legacy_detail(point_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    return entry


@router.post("/sample-points/{point_id}/legacy")
def post_legacy_detail(point_id: int, payload: V2Payload) -> dict[str, Any]:
    entry, message, accepted = pc.legacy_update(point_id, payload.values)
    if entry is None:
        raise HTTPException(status_code=404, detail=message)
    if not accepted:
        return {"ok": False, "message": message, "entry": entry, "accepted": False}
    return {"ok": True, "message": message, "entry": entry, "accepted": True}


# ============================================================
# 迁移与迁移回执
# ============================================================

@router.post("/sample-points/{point_id}/migrate")
def migrate_one(point_id: int, payload: V2Payload | None = None) -> dict[str, Any]:
    values = (payload.values if payload else {}) or {}
    receipt = pc.migrate_point(
        point_id,
        batch=str(values.get("迁移批次") or pc.DEFAULT_BATCH),
        operator=str(values.get("办理人") or "登记员"),
    )
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    return _ok(receipt, receipt.get("结论", "迁移已办理"))


@router.post("/migrations")
def migrate_batch(payload: V2Payload | None = None) -> dict[str, Any]:
    values = (payload.values if payload else {}) or {}
    receipts = pc.migrate_all(
        batch=str(values.get("迁移批次") or pc.DEFAULT_BATCH),
        operator=str(values.get("办理人") or "管理员"),
    )
    return _ok(receipts, f"已完成 {len(receipts)} 个点位的迁移办理")


@router.get("/migrations")
def list_receipts(
    point_no: str | None = Query(default=None),
    batch: str | None = Query(default=None),
) -> dict[str, Any]:
    items = pc.list_receipts(point_no=point_no, batch=batch)
    return {"items": items, "total": len(items)}


@router.get("/migrations/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    item = pc.get_receipt(receipt_no)
    if item is None:
        raise HTTPException(status_code=404, detail=f"迁移回执 {receipt_no} 不存在")
    return item


@router.post("/migrations/{receipt_no}/verify")
def verify_receipt(receipt_no: str) -> dict[str, Any]:
    result = pc.verify_receipt(receipt_no)
    if result is None:
        raise HTTPException(status_code=404, detail=f"迁移回执 {receipt_no} 不存在")
    return result


# ============================================================
# 现场测绘
# ============================================================

@router.get("/sample-points/{point_id}/surveys")
def get_surveys(point_id: int) -> dict[str, Any]:
    items = pc.list_surveys(point_id)
    if items is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    return {"items": items, "total": len(items)}


@router.post("/sample-points/{point_id}/surveys")
def submit_survey(point_id: int, payload: V2Payload) -> dict[str, Any]:
    entry, error = pc.submit_survey(point_id, payload.values)
    return _fail(error) if entry is None else _ok(entry, "现场测绘已登记")


@router.post("/sample-points/{point_id}/surveys/adopt")
def adopt_survey(point_id: int, payload: V2Payload | None = None) -> dict[str, Any]:
    values = (payload.values if payload else {}) or {}
    receipt, error = pc.adopt_survey(
        point_id,
        phase=str(values.get("阶段") or "迁址后"),
        operator=str(values.get("办理人") or "登记员"),
    )
    return _fail(error) if receipt is None else _ok(receipt, receipt.get("结论", "已采纳现场测绘"))


# ============================================================
# 采样任务 / 到点回执 / 派船
# ============================================================

@router.post("/tasks")
def create_task(payload: V2Payload) -> dict[str, Any]:
    entry, error = pt.create_task(payload.values)
    return _fail(error) if entry is None else _ok(entry, "采样任务已提交")


@router.get("/tasks")
def list_tasks(point_no: str | None = Query(default=None)) -> dict[str, Any]:
    items = pt.list_tasks(point_no=point_no)
    return {"items": items, "total": len(items)}


@router.get("/tasks/{task_no}")
def get_task(task_no: str) -> dict[str, Any]:
    entry = pt.get_task(task_no)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_no} 不存在")
    return entry


@router.post("/tasks/{task_no}/arrivals")
def record_arrival(task_no: str, payload: V2Payload) -> dict[str, Any]:
    entry, error = pt.record_arrival(task_no, payload.values)
    return _fail(error) if entry is None else _ok(entry, "到点回执已记在原任务上")


@router.get("/tasks/{task_no}/reconcile")
def reconcile_task(task_no: str) -> dict[str, Any]:
    entry = pt.reconcile_task(task_no)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_no} 不存在")
    return entry


@router.post("/dispatches")
def request_dispatch(payload: V2Payload) -> dict[str, Any]:
    entry, error = pt.request_dispatch(payload.values)
    return _fail(error) if entry is None else _ok(entry, "已向新址派船")


@router.get("/dispatches")
def list_dispatches(point_no: str | None = Query(default=None)) -> dict[str, Any]:
    items = pt.list_dispatches(point_no=point_no)
    return {"items": items, "total": len(items)}


@router.get("/sample-points/{point_id}/dispatch-need")
def dispatch_need(point_id: int) -> dict[str, Any]:
    if pc._point_by_id(point_id) is None:
        raise HTTPException(status_code=404, detail=f"采样点位 {point_id} 不存在")
    return pt.dispatch_need(point_id)


# ============================================================
# 水质检测 v2
# ============================================================

@router.post("/water-quality")
def create_quality(payload: V2Payload) -> dict[str, Any]:
    entry, error = pc.create_quality_record(payload.values)
    return _fail(error) if entry is None else _ok(entry, "检测记录已登记")


@router.get("/water-quality/{record_id}/reconcile")
def reconcile_quality(record_id: int) -> dict[str, Any]:
    entry = pc.reconcile_quality(record_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"检测记录 {record_id} 不存在")
    return entry
