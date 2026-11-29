"""采样任务、到点回执与派船：兼容旧任务航迹与 v2 新址派船。

要点：
- 无论旧客户端还是 v2，同一「点位编号」始终解析到同一个采样点对象；
  找不到编号时拒绝办理，绝不因旧标签另建对象。
- 到点必须记在原任务编号上；切换期间从旧任务申请到点不会复制任务。
- 旧任务航迹只按迁址前测绘核销；新版向新址派船必须采纳迁址后测绘。
- 旧标签重送不能覆盖已现场测绘的点位。
"""
from __future__ import annotations

from typing import Any

from datetime import datetime

from app.services.point_coordinates import (
    PHASES,
    legacy_resubmission_guard as pc_legacy_guard,
    deployment_eligibility,
    distance_m,
    ensure_seeded,
    identity,
    now_text,
    point_no_of,
    _point_by_id,
    _point_by_no,
    _surveys_for,
)

TASK_STATE = {"tasks": {}, "arrivals": {}, "dispatches": [], "seq": {}}
ENDPOINT_TOLERANCE_M = 50.0
CLIENTS = {"legacy": "旧客户端", "v2": "v2"}


def _ensure() -> None:
    ensure_seeded()


def _next_task_id(prefix: str) -> str:
    year = datetime.now().year
    key = f"{prefix}-{year}"
    TASK_STATE["seq"][key] = int(TASK_STATE["seq"].get(key, 0)) + 1
    return f"{key}-{TASK_STATE['seq'][key]:04d}"


def _point_of(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    _ensure()
    if values.get("点位ID") is not None:
        row = _point_by_id(int(values["点位ID"]))
        return (row, "") if row else (None, f"采样点位 {values['点位ID']} 不存在")
    if values.get("点位编号"):
        row = _point_by_no(str(values["点位编号"]))
        return (row, "") if row else (None, f"点位编号 {values['点位编号']} 不存在，不能新建对象")
    return None, "缺少点位编号"


def _client_key(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if text in ("legacy", "旧客户端", "旧页面", "旧版"):
        return "legacy"
    if text in ("v2", "新版", "v2客户端"):
        return "v2"
    return None


def _normalize_route(raw: Any) -> list[dict[str, Any]]:
    route: list[dict[str, Any]] = []
    for item in raw or []:
        if isinstance(item, dict):
            lat = item.get("纬度")
            lon = item.get("经度")
            at = item.get("时刻") or now_text()
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            lat, lon = item[0], item[1]
            at = item[2] if len(item) > 2 else now_text()
        else:
            continue
        try:
            route.append({"时刻": str(at), "纬度": float(lat), "经度": float(lon)})
        except (TypeError, ValueError):
            continue
    return route


def create_task(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """旧页面/新版提交采样任务，按点位编号绑定到同一采样点。"""
    row, error = _point_of(values)
    if row is None:
        return None, error
    client = _client_key(values.get("客户端"))
    if client is None:
        return None, "客户端必须是 legacy 或 v2"

    point_no = point_no_of(row)
    task_no = str(values.get("任务编号") or "").strip() or _next_task_id("TASK")
    existing = TASK_STATE["tasks"].get(task_no)
    if existing is not None:
        if existing.get("点位编号") != point_no:
            return None, f"任务编号 {task_no} 已绑定其他点位，旧标签不能改成另一个对象"
        return dict(existing), ""

    task = {
        "任务编号": task_no,
        "点位编号": point_no,
        "点位ID": int(row.get("id", 0)),
        "点位身份指纹": identity(int(row["id"]))["身份指纹"],
        "客户端": client,
        "客户端名称": CLIENTS[client],
        "世代": "旧任务" if client == "legacy" else "新任务",
        "提交时坐标标签": str(values.get("点位坐标") or row.get("_v2_legacy_label", "")),
        "状态": str(values.get("状态") or "已出船"),
        "航迹": _normalize_route(values.get("航迹")),
        "到点回执": None,
        "创建时间": now_text(),
    }
    TASK_STATE["tasks"][task_no] = task
    return dict(task), ""


def list_tasks(point_no: str | None = None) -> list[dict[str, Any]]:
    _ensure()
    tasks = list(TASK_STATE["tasks"].values())
    if point_no:
        tasks = [task for task in tasks if task.get("点位编号") == point_no]
    return [dict(task) for task in tasks]


def get_task(task_no: str) -> dict[str, Any] | None:
    _ensure()
    task = TASK_STATE["tasks"].get(task_no)
    return dict(task) if task else None


def record_arrival(task_no: str, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """在指定原任务上记录到点回执，不新建任务、不改点位身份。"""
    _ensure()
    original_no = str(values.get("原任务编号") or task_no)
    if original_no != task_no:
        return None, f"到点必须记在原任务 {task_no} 上，不能改写为 {original_no}"
    task = TASK_STATE["tasks"].get(original_no)
    if task is None:
        return None, f"原任务 {original_no} 不存在，不能凭新编号另起任务"
    if task.get("到点回执"):
        return None, f"任务 {original_no} 已有到点回执，重复到点不覆盖"

    client = _client_key(values.get("客户端") or task.get("客户端"))
    if client is None:
        return None, "客户端必须是 legacy 或 v2"
    row = _point_by_id(int(task["点位ID"]))
    if row is None:
        return None, "任务关联的采样点已不存在"

    arrival = {
        "回执编号": _next_task_id("ARR"),
        "任务编号": original_no,
        "点位编号": point_no_of(row),
        "点位ID": int(row.get("id", 0)),
        "点位身份指纹": identity(int(row["id"]))["身份指纹"],
        "申请客户端": CLIENTS[client],
        "到点时间": str(values.get("到点时间") or now_text()),
        "记录时间": now_text(),
        "备注": str(values.get("备注") or ""),
    }
    for field in ("纬度", "经度"):
        if values.get(field) is not None:
            try:
                arrival[field] = float(values[field])
            except (TypeError, ValueError):
                return None, f"到点{field}不是有效数值"
    TASK_STATE["arrivals"][arrival["回执编号"]] = arrival
    task["到点回执"] = arrival
    task["状态"] = "已到点"
    return dict(arrival), ""


def _route_endpoint(task: dict[str, Any]) -> dict[str, float] | None:
    route = task.get("航迹") or []
    if not route:
        return None
    return {"纬度": route[-1]["纬度"], "经度": route[-1]["经度"]}


def _nearest_survey(row: dict[str, Any], lat: float, lon: float) -> tuple[dict[str, Any] | None, float | None]:
    surveys = [s for s in _surveys_for(point_no_of(row)) if s.get("有效")]
    best: tuple[dict[str, Any] | None, float | None] = (None, None)
    for survey in surveys:
        meters = distance_m(lat, lon, survey["纬度"], survey["经度"])
        if best[1] is None or meters < best[1]:
            best = (survey, meters)
    return best


def reconcile_task(task_no: str) -> dict[str, Any] | None:
    """复核旧任务航迹按哪次测绘核销，并给出未采位置是否需再派。"""
    _ensure()
    task = TASK_STATE["tasks"].get(task_no)
    if task is None:
        return None
    row = _point_by_id(int(task["点位ID"]))
    if row is None:
        return None

    endpoint = _route_endpoint(task)
    route = task.get("航迹") or []
    surveys = [s for s in _surveys_for(point_no_of(row)) if s.get("有效")]

    closure: dict[str, Any] = {
        "航迹点数": len(route),
        "端点": endpoint,
        "核销测绘编号": None,
        "核销阶段": None,
        "核销结论": "航迹为空，无法核销",
        "端点距测绘点米": None,
    }
    if endpoint:
        survey, meters = _nearest_survey(row, endpoint["纬度"], endpoint["经度"])
        if survey is None:
            closure["核销结论"] = "点位没有可用测绘，无法核销"
        else:
            meters = round(meters or 0.0, 1)
            closure["端点距测绘点米"] = meters
            closure["核销测绘编号"] = survey["测绘编号"]
            closure["核销阶段"] = survey["阶段"]
            closure["核销结论"] = (
                f"航迹终点落入{survey['阶段']}测绘点{meters}米范围，按{survey['阶段']}核销"
                if meters <= ENDPOINT_TOLERANCE_M
                else f"航迹终点距最近{survey['阶段']}测绘点{meters}米，超过{ENDPOINT_TOLERANCE_M:.0f}米，无法核销"
            )
            # 沿途是否经过另一阶段测绘点，便于说明航迹只覆盖迁址前区域。
            if route:
                others = [s for s in surveys if s["测绘编号"] != survey["测绘编号"]]
                if others:
                    near = min(
                        distance_m(p["纬度"], p["经度"], others[0]["纬度"], others[0]["经度"])
                        for p in route
                    )
                    closure["沿途距另一测绘点最近米"] = round(near, 1)

    dispatch_info = dispatch_need(int(row["id"]))
    return {
        "任务编号": task_no,
        "点位编号": point_no_of(row),
        "任务状态": task.get("状态"),
        "到点回执": task.get("到点回执"),
        "航迹核销": closure,
        "未采位置": dispatch_info,
        "旧标签重送": pc_legacy_guard(int(row["id"]), task.get("提交时坐标标签", "")),
        "当前坐标身份": identity(int(row["id"])),
    }


# ============================================================
# 派船
# ============================================================

def _adopted_phase(row: dict[str, Any]) -> str | None:
    return row.get("_v2_survey_phase") if row.get("_v2_survey_ids") else None


def request_dispatch(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """新版向新址请求派船：必须采纳迁址后测绘且坐标可用于新布点。"""
    row, error = _point_of(values)
    if row is None:
        return None, error
    eligibility = deployment_eligibility(int(row["id"])) or {}
    if not eligibility.get("可用于新布点"):
        return None, eligibility.get("原因", "点位坐标不能用于新布点")

    phase = _adopted_phase(row)
    surveys = [s for s in _surveys_for(point_no_of(row)) if s.get("有效")]
    if surveys and phase != "迁址后":
        return None, "新址派船必须采纳迁址后测绘，当前采纳的是迁址前点位"

    survey_ids = row.get("_v2_survey_ids") or {}
    survey_id = survey_ids.get("迁址后")
    existing = [d for d in TASK_STATE["dispatches"]
                if d.get("点位编号") == point_no_of(row) and d.get("测绘编号") == survey_id
                and d.get("状态") in ("已派船", "已到点")]
    if existing:
        return None, f"新址已派船（{existing[-1]['派船编号']}），不重复派船"

    dispatch = {
        "派船编号": _next_task_id("DSP"),
        "点位编号": point_no_of(row),
        "点位ID": int(row["id"]),
        "派往阶段": phase,
        "测绘编号": survey_id,
        "纬度": row.get("_v2_lat"),
        "经度": row.get("_v2_lon"),
        "坐标系": row.get("_v2_crs"),
        "迁移回执编号": eligibility.get("迁移回执编号"),
        "状态": "已派船",
        "派船时间": now_text(),
        "备注": str(values.get("备注") or "v2 向新址派船"),
    }
    TASK_STATE["dispatches"].append(dispatch)
    return dict(dispatch), ""


def list_dispatches(point_no: str | None = None) -> list[dict[str, Any]]:
    _ensure()
    items = list(TASK_STATE["dispatches"])
    if point_no:
        items = [d for d in items if d.get("点位编号") == point_no]
    return [dict(item) for item in items]


def dispatch_need(point_id: int) -> dict[str, Any]:
    """判断迁址后未采位置是否需要再派船。"""
    row = _point_by_id(point_id)
    if row is None:
        return {"需要再派": False, "原因": "点位不存在"}
    point_no = point_no_of(row)
    surveys = [s for s in _surveys_for(point_no) if s.get("有效")]
    has_post = any(s["阶段"] == "迁址后" for s in surveys)
    adopted = _adopted_phase(row)
    dispatches = [d for d in TASK_STATE["dispatches"]
                  if d.get("点位编号") == point_no and d.get("状态") in ("已派船", "已到点")]
    post_dispatched = any(d.get("派往阶段") == "迁址后" for d in dispatches)

    if not has_post:
        return {"需要再派": False, "原因": "没有迁址后测绘，无法确定新址", "目标测绘编号": None}
    if adopted != "迁址后":
        return {
            "需要再派": True,
            "原因": "点位尚未采纳迁址后测绘，旧航迹只覆盖迁址前，新址仍需派船",
            "目标测绘编号": next(s["测绘编号"] for s in surveys if s["阶段"] == "迁址后"),
            "已采纳阶段": adopted,
        }
    if not post_dispatched:
        return {
            "需要再派": True,
            "原因": "旧任务航迹与到点均按迁址前核销，新址尚未派船",
            "目标测绘编号": (row.get("_v2_survey_ids") or {}).get("迁址后"),
            "已采纳阶段": adopted,
        }
    return {
        "需要再派": False,
        "原因": "新址已有派船记录，未采位置无需再派",
        "目标测绘编号": (row.get("_v2_survey_ids") or {}).get("迁址后"),
        "已采纳阶段": adopted,
    }


def seed_legacy_tasks() -> None:
    """种下海河-07 的旧任务：两次现场签收测绘、已出船但未记到点回执。"""
    row = _point_by_no("SAMP-0007")
    if row is None:
        return
    from app.services.point_coordinates import seed_survey

    surveys = _surveys_for("SAMP-0007")
    if not surveys:
        seed_survey(int(row["id"]), "迁址前", 39.140000, 117.200000,
                    signed_by="测绘队-王工", signed_at="2026-11-25 09:30:00")
        seed_survey(int(row["id"]), "迁址后", 39.140000, 117.201158,
                    signed_by="测绘队-王工", signed_at="2026-11-25 11:10:00")

    if TASK_STATE["tasks"]:
        return
    TASK_STATE["tasks"]["TASK-2026-0001"] = {
        "任务编号": "TASK-2026-0001",
        "点位编号": "SAMP-0007",
        "点位ID": int(row["id"]),
        "点位身份指纹": identity(int(row["id"]))["身份指纹"],
        "客户端": "legacy",
        "客户端名称": "旧客户端",
        "世代": "旧任务",
        "提交时坐标标签": row.get("_v2_legacy_label", "海河-07"),
        "状态": "已出船",
        "航迹": [
            {"时刻": "2026-11-25 08:10:00", "纬度": 39.138800, "经度": 117.198000},
            {"时刻": "2026-11-25 08:40:00", "纬度": 39.139600, "经度": 117.199200},
            {"时刻": "2026-11-25 09:05:00", "纬度": 39.139900, "经度": 117.199900},
        ],
        "到点回执": None,
        "创建时间": "2026-11-25 08:00:00",
    }
    TASK_STATE["seq"]["TASK-2026"] = max(
        int(TASK_STATE["seq"].get("TASK-2026", 0)), 1
    )
