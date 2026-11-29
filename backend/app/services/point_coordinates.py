"""采样点位 v2 坐标：迁移、现场测绘、迁移回执与水质复核。

与业务约定的对应关系：

1. 迁移只把能严格解析的旧坐标串折算成经纬度；占位标签（如「海河-07」）
   保持未定位，非法数值（如纬度 95）记为校验失败，两者都不会被折算成
   有效经纬度。
2. 旧客户端继续按「点位坐标」留存标签读写；已现场测绘的点位不会被旧标签
   改成另一个对象，也不会被旧标签覆盖坐标。
3. 现场测绘是独立证据：迁址前、迁址后各一次、均需现场签收，两次点位相距
   约一百米；迁移回执记录采用的测绘编号并带核对码，可反复核对。
4. 水质检测按迁移回执判断坐标能否用于新布点；历史检测仍按原采样点编号复核。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from typing import Any

from app.store import store

MODULE = "sample_point"
CRS_ALLOWED = ("WGS84", "CGCS2000")
LEGACY_DEFAULT_CRS = "WGS84"
# 旧 N/E 坐标串未注明坐标系，按历史约定视为 WGS84；显式字段按填写值处理。
LEGACY_TEXT_CRS = "WGS84"
PHASES = ("迁址前", "迁址后")
DEFAULT_BATCH = "V2-MIGRATION-001"

STATUS_PENDING = "待迁移"
STATUS_MIGRATED = "已迁移"
STATUS_SURVEYED = "已定位（现场测绘）"
STATUS_EXISTING = "已定位（既有经纬度）"
STATUS_UNLOCATED = "未定位"
STATUS_INVALID = "校验失败"
LOCATED_STATUSES = (STATUS_PENDING, STATUS_MIGRATED, STATUS_SURVEYED, STATUS_EXISTING)

SURVEY_PAIR_MIN_M = 80.0
SURVEY_PAIR_MAX_M = 120.0

# 迁移/测绘/到点等运行时数据放在服务内，不注册成第 19 个业务模块；
# 模块重新导入（测试隔离方式）时随内存仓库一起重建。
STATE: dict[str, Any] = {
    "seeded": False,
    "receipts": {},
    "receipt_order": [],
    "latest_receipt": {},
    "surveys": {},
    "tasks": {},
    "arrivals": {},
    "dispatches": [],
    "seq": {},
}

_COORD_RE = re.compile(
    r"^\s*N\s*(?P<lat>[+-]?\d+(?:\.\d+)?)\s*[,\s]\s*E\s*(?P<lon>[+-]?\d+(?:\.\d+)?)"
    r"\s*(?:\(\s*(?P<crs>[A-Za-z0-9_-]+)\s*\))?\s*$",
    re.IGNORECASE,
)
_PLAIN_RE = re.compile(
    r"^\s*(?P<lat>[+-]?\d+(?:\.\d+)?)\s*[,，]\s*(?P<lon>[+-]?\d+(?:\.\d+)?)"
    r"\s*(?:\(\s*(?P<crs>[A-Za-z0-9_-]+)\s*\))?\s*$"
)


# ============================================================
# 基础工具
# ============================================================

def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _norm_crs(value: Any) -> str | None:
    text = str(value or "").strip().upper().replace("-", "").replace("_", "")
    if text in ("CGCS2000", "2000"):
        return "CGCS2000"
    if text in ("WGS84", "WGS"):
        return "WGS84"
    return None


def _coord_valid(lat: float, lon: float) -> bool:
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine 球面距离，单位米。"""
    radius = 6371008.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (math.sin(d_phi / 2) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2)
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def parse_legacy_coordinate(raw: Any) -> dict[str, Any]:
    """严格解析旧坐标串，返回 numeric / placeholder / invalid 三类结论。

    只有 numeric 才带经纬度；占位标签与非法数值一律不带坐标。
    """
    text = "" if raw is None else str(raw).strip()
    if not text:
        return {"kind": "placeholder", "reason": "坐标为空，无法推算经纬度"}

    match = _COORD_RE.match(text) or _PLAIN_RE.match(text)
    if match:
        lat = _to_float(match.group("lat"))
        lon = _to_float(match.group("lon"))
        crs = _norm_crs(match.group("crs")) if match.group("crs") else LEGACY_TEXT_CRS
        if lat is None or lon is None:
            return {"kind": "invalid", "reason": "经纬度数值无法解析"}
        if not _coord_valid(lat, lon):
            return {"kind": "invalid", "reason": f"经纬度超出合法范围：N{lat} E{lon}"}
        if crs is None:
            return {"kind": "invalid", "reason": "坐标系不在允许范围（WGS84/CGCS2000）"}
        return {"kind": "numeric", "lat": lat, "lon": lon, "crs": crs}

    # 有经纬度意味的字符和数字，但格式无法严格解析：不能猜值。
    if re.search(r"\d", text) and re.search(r"[NnEe]", text):
        return {"kind": "invalid", "reason": "坐标串格式无法严格解析，不得折算"}
    return {"kind": "placeholder", "reason": "占位标签，无法推算经纬度"}


def point_no_of(row: dict[str, Any]) -> str:
    return str(
        row.get("_v2_point_no")
        or row.get("点位编号")
        or row.get("登记编号")
        or f"SAMP-{int(row.get('id', 0)):04d}"
    )


def _next_id(prefix: str) -> str:
    year = datetime.now().year
    key = f"{prefix}-{year}"
    STATE["seq"][key] = int(STATE["seq"].get(key, 0)) + 1
    return f"{key}-{STATE['seq'][key]:04d}"


def _fingerprint(*parts: Any) -> str:
    text = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ============================================================
# 点位 v2 状态初始化
# ============================================================

def _clear_parsed(row: dict[str, Any]) -> None:
    row["_v2_lat"] = None
    row["_v2_lon"] = None
    row["_v2_crs"] = None


def _apply_parse(row: dict[str, Any], parsed: dict[str, Any], source: str) -> None:
    if parsed["kind"] == "numeric":
        row["_v2_lat"] = parsed["lat"]
        row["_v2_lon"] = parsed["lon"]
        row["_v2_crs"] = parsed["crs"]
        if source == "既有经纬度":
            row["_v2_status"] = STATUS_EXISTING
        elif source == "旧坐标串折算":
            row["_v2_status"] = STATUS_MIGRATED
        else:
            row["_v2_status"] = STATUS_PENDING
        row["_v2_source"] = source
        row["_v2_reason"] = ""
        row["_v2_reject"] = None
    elif parsed["kind"] == "invalid":
        _clear_parsed(row)
        row["_v2_status"] = STATUS_INVALID
        row["_v2_source"] = "校验失败"
        row["_v2_reason"] = parsed["reason"]
        row["_v2_reject"] = {"原始值": row.get("_v2_legacy_label"), "原因": parsed["reason"]}
    else:
        _clear_parsed(row)
        row["_v2_status"] = STATUS_UNLOCATED
        row["_v2_source"] = "占位标签"
        row["_v2_reason"] = parsed["reason"]
        row["_v2_reject"] = None


def init_point(
    row: dict[str, Any],
    *,
    point_no: str | None = None,
    legacy_label: str | None = None,
) -> dict[str, Any]:
    """给一条采样点补齐 v2 坐标状态；重复调用幂等。"""
    if row.get("_v2_point_no") and point_no is None and "_v2_status" in row:
        row.setdefault("_v2_survey_ids", None)
        row.setdefault("_v2_survey_phase", None)
        return row

    row["_v2_point_no"] = point_no or point_no_of(row)
    label = row.get("点位坐标") if legacy_label is None else legacy_label
    row["_v2_legacy_label"] = "" if label is None else str(label)
    row.setdefault("_v2_survey_ids", None)
    row.setdefault("_v2_survey_phase", None)

    # 显式经纬度字段优先（例如 v2 直接登记的点位）。
    explicit_lat = _to_float(row.get("纬度"))
    explicit_lon = _to_float(row.get("经度"))
    if explicit_lat is not None and explicit_lon is not None:
        row["_v2_lat"] = explicit_lat
        row["_v2_lon"] = explicit_lon
        row["_v2_crs"] = _norm_crs(row.get("坐标系")) or LEGACY_DEFAULT_CRS
        row["_v2_status"] = STATUS_EXISTING
        row["_v2_source"] = "既有经纬度"
        row["_v2_reason"] = ""
        row["_v2_reject"] = None
        return row

    parsed = parse_legacy_coordinate(row["_v2_legacy_label"])
    # 旧文本里的正式经纬度视为既有经纬度；占位标签/非法串分别归入未定位/校验失败。
    _apply_parse(row, parsed, "既有经纬度" if parsed["kind"] == "numeric" else "占位标签")
    return row


def ensure_seeded() -> None:
    if STATE["seeded"]:
        return
    STATE["seeded"] = True
    for row in store.rows(MODULE):
        init_point(row)
    from app.services.point_tasks import seed_legacy_tasks  # 延迟导入避免循环依赖
    seed_legacy_tasks()


def _point_by_no(point_no: str) -> dict[str, Any] | None:
    ensure_seeded()
    for row in store.rows(MODULE):
        if point_no_of(row) == point_no:
            return row
    return None


def _point_by_id(point_id: int) -> dict[str, Any] | None:
    ensure_seeded()
    row = store.find(MODULE, int(point_id))
    if row is not None:
        init_point(row)
    return row


def _point_identity(row: dict[str, Any]) -> str:
    return _fingerprint("sample_point", int(row.get("id", 0)), point_no_of(row),
                        str(row.get("登记编号", "")))


def point_view(row: dict[str, Any]) -> dict[str, Any]:
    init_point(row)
    latest = _latest_receipt(point_no_of(row))
    return {
        "点位ID": int(row.get("id", 0)),
        "点位编号": point_no_of(row),
        "登记编号": row.get("登记编号", ""),
        "原始坐标标签": row.get("_v2_legacy_label", ""),
        "纬度": row.get("_v2_lat"),
        "经度": row.get("_v2_lon"),
        "坐标系": row.get("_v2_crs"),
        "坐标状态": row.get("_v2_status"),
        "坐标来源": row.get("_v2_source", ""),
        "未定位原因": row.get("_v2_reason", ""),
        "校验失败详情": row.get("_v2_reject"),
        "采用测绘编号": (row.get("_v2_survey_ids") or {}).get(row.get("_v2_survey_phase") or ""),
        "迁移回执编号": latest["回执编号"] if latest else None,
        "坐标身份指纹": _point_identity(row),
    }


# ============================================================
# 迁移回执
# ============================================================

_RECEIPT_FIELDS = (
    "回执编号", "点位编号", "点位ID", "迁移批次", "结论", "坐标状态",
    "纬度", "经度", "坐标系", "采用测绘编号", "测绘编号", "旧坐标标签", "创建时间",
)


def _receipt_checksum(receipt: dict[str, Any]) -> str:
    canonical = {field: receipt.get(field) for field in _RECEIPT_FIELDS}
    text = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _latest_receipt(point_no: str) -> dict[str, Any] | None:
    receipt_no = STATE["latest_receipt"].get(point_no)
    return STATE["receipts"].get(receipt_no) if receipt_no else None


def _issue_receipt(
    row: dict[str, Any],
    *,
    batch: str,
    decision: str,
    operator: str,
    surveys: dict[str, str] | None = None,
) -> dict[str, Any]:
    point_no = point_no_of(row)
    latest = _latest_receipt(point_no)
    survey_ids = surveys or (row.get("_v2_survey_ids") or {})
    adopted = survey_ids.get(row.get("_v2_survey_phase") or "") if survey_ids else None

    probe = {
        "点位编号": point_no,
        "点位ID": int(row.get("id", 0)),
        "迁移批次": batch,
        "结论": decision,
        "坐标状态": row.get("_v2_status"),
        "纬度": row.get("_v2_lat"),
        "经度": row.get("_v2_lon"),
        "坐标系": row.get("_v2_crs"),
        "采用测绘编号": adopted,
        "测绘编号": survey_ids,
        "旧坐标标签": row.get("_v2_legacy_label", ""),
    }
    if latest and all(latest.get(key) == value for key, value in probe.items()):
        return latest

    receipt = {
        "回执编号": _next_id("MIG"),
        **probe,
        "办事角色": "登记员",
        "办理人": operator,
        "创建时间": now_text(),
        "复核次数": 0,
        "最近复核时间": None,
        "上一版回执": latest["回执编号"] if latest else None,
    }
    receipt["核对码"] = _receipt_checksum(receipt)
    STATE["receipts"][receipt["回执编号"]] = receipt
    STATE["receipt_order"].append(receipt["回执编号"])
    STATE["latest_receipt"][point_no] = receipt["回执编号"]
    return receipt


def migrate_point(
    point_id: int,
    *,
    batch: str = DEFAULT_BATCH,
    operator: str = "登记员",
) -> dict[str, Any] | None:
    """办理单点迁移。重复办理返回同一回执；已测绘点位不被字符串坐标覆盖。"""
    row = _point_by_id(point_id)
    if row is None:
        return None

    paired_ids = _complete_survey_ids(row)
    if paired_ids:
        surveys = _surveys_for(point_no_of(row))
        before = next(s for s in surveys if s["测绘编号"] == paired_ids["迁址前"])
        row["_v2_survey_ids"] = paired_ids
        if before.get("配对状态") != "一致":
            return _issue_receipt(
                row, batch=batch, operator=operator,
                decision=f"两次测绘相距{before.get('配对距离米')}米，与约一百米不一致，暂不折算",
            )
        row["_v2_survey_phase"] = "迁址后"
        _apply_survey(row, "迁址后")
        decision = "采用迁址后现场测绘，旧坐标标签不参与折算"
    elif row.get("_v2_status") == STATUS_EXISTING:
        decision = "既有经纬度，按原值登记"
    else:
        parsed = parse_legacy_coordinate(row.get("_v2_legacy_label"))
        if parsed["kind"] == "numeric":
            _apply_parse(row, parsed, "旧坐标串折算")
            row["_v2_survey_ids"] = None
            row["_v2_survey_phase"] = None
            decision = "旧坐标串折算为经纬度"
        elif parsed["kind"] == "invalid":
            _apply_parse(row, parsed, "校验失败")
            decision = "校验失败，保持未定位"
        else:
            _apply_parse(row, parsed, "占位标签")
            decision = "占位标签无法推算，保持未定位"

    return _issue_receipt(row, batch=batch, decision=decision, operator=operator)


def migrate_all(*, batch: str = DEFAULT_BATCH, operator: str = "管理员") -> list[dict[str, Any]]:
    ensure_seeded()
    return [migrate_point(row["id"], batch=batch, operator=operator)
            for row in store.rows(MODULE)]


def list_receipts(point_no: str | None = None, batch: str | None = None) -> list[dict[str, Any]]:
    ensure_seeded()
    items = [STATE["receipts"][no] for no in STATE["receipt_order"]]
    if point_no:
        items = [item for item in items if item.get("点位编号") == point_no]
    if batch:
        items = [item for item in items if item.get("迁移批次") == batch]
    return [dict(item) for item in items]


def get_receipt(receipt_no: str) -> dict[str, Any] | None:
    ensure_seeded()
    item = STATE["receipts"].get(receipt_no)
    return dict(item) if item else None


def verify_receipt(receipt_no: str) -> dict[str, Any] | None:
    """重复核对迁移回执：重算核对码，记录核对次数。"""
    ensure_seeded()
    receipt = STATE["receipts"].get(receipt_no)
    if receipt is None:
        return None
    expected = _receipt_checksum(receipt)
    actual = receipt.get("核对码")
    receipt["复核次数"] = int(receipt.get("复核次数", 0)) + 1
    receipt["最近复核时间"] = now_text()
    return {
        "回执编号": receipt_no,
        "核对码": actual,
        "重算核对码": expected,
        "核对通过": expected == actual,
        "复核次数": receipt["复核次数"],
        "最近复核时间": receipt["最近复核时间"],
        "点位编号": receipt.get("点位编号"),
        "结论": receipt.get("结论"),
        "坐标状态": receipt.get("坐标状态"),
        "采用测绘编号": receipt.get("采用测绘编号"),
    }


# ============================================================
# 现场测绘
# ============================================================

def _surveys_for(point_no: str) -> list[dict[str, Any]]:
    return STATE["surveys"].setdefault(point_no, [])


def list_surveys(point_id: int) -> list[dict[str, Any]] | None:
    row = _point_by_id(point_id)
    if row is None:
        return None
    return [dict(item) for item in _surveys_for(point_no_of(row))]


def submit_survey(point_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    row = _point_by_id(point_id)
    if row is None:
        return None, f"采样点位 {point_id} 不存在"

    phase = str(values.get("阶段") or "").strip()
    if phase not in PHASES:
        return None, "阶段必须是「迁址前」或「迁址后」"
    signed_by = str(values.get("现场签收人") or "").strip()
    if not signed_by:
        return None, "现场测绘必须记录现场签收人，未签收不得生效"

    lat = _to_float(values.get("纬度"))
    lon = _to_float(values.get("经度"))
    if lat is None or lon is None:
        return None, "现场测绘缺少有效经纬度"
    if not _coord_valid(lat, lon):
        return None, f"测绘经纬度超出合法范围：N{lat} E{lon}"
    crs = _norm_crs(values.get("坐标系") or LEGACY_DEFAULT_CRS)
    if crs is None:
        return None, "坐标系不在允许范围（WGS84/CGCS2000）"

    point_no = point_no_of(row)
    surveys = _surveys_for(point_no)
    if any(item["阶段"] == phase and item.get("有效") for item in surveys):
        return None, f"{phase}已有现场签收的测绘，重复提交不覆盖"

    survey = {
        "测绘编号": _next_id("SUR"),
        "点位编号": point_no,
        "点位ID": int(row.get("id", 0)),
        "阶段": phase,
        "纬度": lat,
        "经度": lon,
        "坐标系": crs,
        "现场签收人": signed_by,
        "签收时间": str(values.get("签收时间") or now_text()),
        "提交时间": now_text(),
        "有效": True,
        "配对距离米": None,
        "配对状态": "待配对",
    }
    surveys.append(survey)
    _pair_surveys(surveys)
    return dict(survey), ""


def _pair_surveys(surveys: list[dict[str, Any]]) -> None:
    before = next((s for s in surveys if s["阶段"] == "迁址前" and s.get("有效")), None)
    after = next((s for s in surveys if s["阶段"] == "迁址后" and s.get("有效")), None)
    if not before or not after:
        return
    meters = round(distance_m(before["纬度"], before["经度"], after["纬度"], after["经度"]), 1)
    status = "一致" if SURVEY_PAIR_MIN_M <= meters <= SURVEY_PAIR_MAX_M else "偏差异常"
    for survey in (before, after):
        survey["配对距离米"] = meters
        survey["配对状态"] = status


def _complete_survey_ids(row: dict[str, Any]) -> dict[str, str] | None:
    surveys = _surveys_for(point_no_of(row))
    before = next((s for s in surveys if s["阶段"] == "迁址前" and s.get("有效")), None)
    after = next((s for s in surveys if s["阶段"] == "迁址后" and s.get("有效")), None)
    if not before or not after:
        return None
    return {"迁址前": before["测绘编号"], "迁址后": after["测绘编号"]}


def _apply_survey(row: dict[str, Any], phase: str) -> dict[str, Any] | None:
    surveys = _surveys_for(point_no_of(row))
    chosen = next((s for s in surveys if s["阶段"] == phase and s.get("有效")), None)
    if chosen is None:
        return None
    row["_v2_lat"] = chosen["纬度"]
    row["_v2_lon"] = chosen["经度"]
    row["_v2_crs"] = chosen["坐标系"]
    row["_v2_status"] = STATUS_SURVEYED
    row["_v2_source"] = f"现场测绘 {chosen['测绘编号']}"
    row["_v2_reason"] = ""
    row["_v2_reject"] = None
    return chosen


def seed_survey(
    point_id: int,
    phase: str,
    lat: float,
    lon: float,
    *,
    crs: str = "WGS84",
    signed_by: str = "测绘队",
    signed_at: str = "2026-11-26 10:00:00",
) -> dict[str, Any] | None:
    """写入一条已现场签收的历史测绘，并对成对测绘做距离校验。"""
    ensure_seeded()
    row = _point_by_id(point_id)
    if row is None or phase not in PHASES:
        return None
    surveys = _surveys_for(point_no_of(row))
    survey = {
        "测绘编号": _next_id("SUR"),
        "点位编号": point_no_of(row),
        "点位ID": int(row.get("id", 0)),
        "阶段": phase,
        "纬度": float(lat),
        "经度": float(lon),
        "坐标系": _norm_crs(crs) or LEGACY_DEFAULT_CRS,
        "现场签收人": signed_by,
        "签收时间": signed_at,
        "提交时间": signed_at,
        "有效": True,
        "配对距离米": None,
        "配对状态": "待配对",
    }
    surveys.append(survey)
    _pair_surveys(surveys)
    return dict(survey)


def adopt_survey(point_id: int, phase: str = "迁址后", operator: str = "登记员") -> tuple[dict[str, Any] | None, str]:
    row = _point_by_id(point_id)
    if row is None:
        return None, f"采样点位 {point_id} 不存在"
    if phase not in PHASES:
        return None, "阶段必须是「迁址前」或「迁址后」"

    surveys = _surveys_for(point_no_of(row))
    before = next((s for s in surveys if s["阶段"] == "迁址前" and s.get("有效")), None)
    after = next((s for s in surveys if s["阶段"] == "迁址后" and s.get("有效")), None)
    if not before or not after:
        return None, "迁址前、迁址后两次现场签收测绘缺一不可"
    if before.get("配对状态") != "一致":
        return None, f"两次测绘相距{before.get('配对距离米')}米，与约一百米不一致，不得采纳"

    _apply_survey(row, phase)
    row["_v2_survey_ids"] = {"迁址前": before["测绘编号"], "迁址后": after["测绘编号"]}
    row["_v2_survey_phase"] = phase

    receipt = _issue_receipt(
        row,
        batch=DEFAULT_BATCH,
        decision=f"采用现场测绘（{phase}），旧坐标标签不覆盖",
        operator=operator,
    )
    return receipt, ""


# ============================================================
# 身份与布点资格
# ============================================================

def identity(point_id: int) -> dict[str, Any] | None:
    row = _point_by_id(point_id)
    if row is None:
        return None
    view = point_view(row)
    view["身份指纹"] = _point_identity(row)
    view["原始采样点编号"] = point_no_of(row)
    return view


def legacy_detail(point_id: int) -> dict[str, Any] | None:
    """旧页面读取：保留旧结构，坐标仍是留存标签。"""
    row = _point_by_id(point_id)
    if row is None:
        return None
    detail = {
        "id": int(row.get("id", 0)),
        "status": row.get("status", ""),
        "点位坐标": row.get("_v2_legacy_label", ""),
        "采样深度": row.get("采样深度", ""),
        "监测指标": row.get("监测指标", ""),
        "采样频次": row.get("采样频次", ""),
        "登记编号": row.get("登记编号", ""),
        "负责人": row.get("负责人", ""),
        "生效版本": row.get("生效版本", ""),
        "备注说明": row.get("备注说明", ""),
        "点位编号": point_no_of(row),
        "身份指纹": _point_identity(row),
        "_v2": point_view(row),
    }
    return detail


def deployment_eligibility(point_id: int) -> dict[str, Any] | None:
    row = _point_by_id(point_id)
    if row is None:
        return None
    point_no = point_no_of(row)
    receipt = _latest_receipt(point_no)
    problems: list[str] = []

    if row.get("_v2_status") not in LOCATED_STATUSES:
        problems.append(f"坐标状态为{row.get('_v2_status')}，不是有效经纬度")
    if row.get("_v2_lat") is None or row.get("_v2_lon") is None:
        problems.append("缺少经纬度")
    if receipt is None:
        problems.append("尚未办理点位迁移回执")
    else:
        if receipt.get("核对码") != _receipt_checksum(receipt):
            problems.append("迁移回执核对码不一致，回执不可信")
        if receipt.get("点位编号") != point_no:
            problems.append("迁移回执与点位编号不匹配")
        if row.get("_v2_status") == STATUS_SURVEYED:
            survey_ids = row.get("_v2_survey_ids") or {}
            if set(survey_ids) != set(PHASES):
                problems.append("现场测绘未成对，缺少迁址前/迁址后之一")
            if receipt.get("采用测绘编号") != survey_ids.get(row.get("_v2_survey_phase") or ""):
                problems.append("回执采用的测绘编号与点位当前测绘不一致")

    return {
        "点位ID": int(row.get("id", 0)),
        "点位编号": point_no,
        "可用于新布点": not problems,
        "原因": "坐标经迁移回执确认，可用于新布点" if not problems else "；".join(problems),
        "迁移回执编号": receipt["回执编号"] if receipt else None,
        "回执核对": {
            "核对码": receipt.get("核对码") if receipt else None,
            "核对通过": bool(receipt) and receipt.get("核对码") == _receipt_checksum(receipt or {}),
            "复核次数": receipt.get("复核次数", 0) if receipt else 0,
        },
        "坐标状态": row.get("_v2_status"),
        "坐标来源": row.get("_v2_source", ""),
        "纬度": row.get("_v2_lat"),
        "经度": row.get("_v2_lon"),
        "坐标系": row.get("_v2_crs"),
    }


# ============================================================
# 水质检测 v2：按回执确认布点，历史检测按原编号复核
# ============================================================

def create_quality_record(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    ensure_seeded()
    point: dict[str, Any] | None = None
    if values.get("点位编号"):
        point = _point_by_no(str(values["点位编号"]))
    elif values.get("点位ID") is not None:
        point = _point_by_id(int(values["点位ID"]))
    if point is None:
        return None, "采样点位不存在，不能登记检测记录"

    missing = [field for field in ("采样日期", "pH值", "溶解氧")
               if not str(values.get(field) or "").strip()]
    if missing:
        return None, f"缺少必填字段：{'、'.join(missing)}"

    rows = store.rows("water_quality")
    record_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
    eligibility = deployment_eligibility(int(point["id"])) or {}
    receipt = _latest_receipt(point_no_of(point))

    record = {
        "id": record_id,
        "status": "已确认" if values.get("确认") is not False else "待确认",
        "pending": values.get("确认") is False,
        "abnormal": False,
        "采样日期": str(values.get("采样日期")),
        "pH值": str(values.get("pH值")),
        "溶解氧": str(values.get("溶解氧")),
        "氨氮浓度": str(values.get("氨氮浓度", "")),
        "所属水域": point.get("_water_name", ""),
        "登记编号": f"WATE-{record_id:04d}",
        "负责人": str(values.get("负责人") or "检测员"),
        "生效版本": "v2",
        "备注说明": str(values.get("备注说明") or "v2 坐标接口上线后的检测记录"),
        "_sample_point_id": int(point["id"]),
        "_sample_point_no": point_no_of(point),
        "_sampled_coord_status": point.get("_v2_status"),
        "_migration_receipt_no": receipt["回执编号"] if receipt else None,
        "_coord_eligible_for_new_point": eligibility.get("可用于新布点", False),
    }
    rows.append(record)
    return dict(record), ""


def reconcile_quality(record_id: int) -> dict[str, Any] | None:
    ensure_seeded()
    record = store.find("water_quality", int(record_id))
    if record is None:
        return None
    point = store.find(MODULE, int(record.get("_sample_point_id", 0))) \
        if record.get("_sample_point_id") is not None else None
    if point is None and record.get("_sample_point_no"):
        point = _point_by_no(str(record["_sample_point_no"]))
    if point is None:
        return {
            "检测记录ID": record_id,
            "历史检测可复核": False,
            "原因": "原采样点已不存在",
        }
    init_point(point)
    declared_no = str(record.get("_sample_point_no") or point_no_of(point))
    current_no = point_no_of(point)
    eligibility = deployment_eligibility(int(point["id"])) or {}
    return {
        "检测记录ID": record_id,
        "原采样点编号": declared_no,
        "点位当前编号": current_no,
        "点位身份指纹": _point_identity(point),
        "身份一致": declared_no == current_no,
        "历史检测可复核": declared_no == current_no,
        "历史检测状态": record.get("status"),
        "采样时坐标状态": record.get("_sampled_coord_status", "旧结构"),
        "迁移回执编号": eligibility.get("迁移回执编号"),
        "回执核对通过": (eligibility.get("回执核对") or {}).get("核对通过", False),
        "坐标可用于新布点": eligibility.get("可用于新布点", False),
        "说明": "历史检测按原采样点编号复核，不因坐标迁移改变归属",
    }


def create_point(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """v2 直接登记点位：可带经纬度或旧标签。"""
    ensure_seeded()
    point_no = str(values.get("点位编号") or "").strip()
    if not point_no:
        return None, "缺少点位编号"
    if _point_by_no(point_no) is not None:
        return None, f"点位编号 {point_no} 已存在，同一编号不能新建对象"

    rows = store.rows(MODULE)
    point_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
    label = str(values.get("点位坐标") or values.get("原始坐标标签") or point_no)
    row = {
        "id": point_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "点位编号": point_no,
        "点位坐标": label,
        "采样深度": str(values.get("采样深度") or ""),
        "监测指标": str(values.get("监测指标") or ""),
        "采样频次": str(values.get("采样频次") or ""),
        "登记编号": str(values.get("登记编号") or f"SAMP-{point_id:04d}"),
        "负责人": str(values.get("负责人") or ""),
        "生效版本": "v2",
        "备注说明": str(values.get("备注说明") or ""),
    }
    if values.get("纬度") is not None and values.get("经度") is not None:
        row["纬度"] = values.get("纬度")
        row["经度"] = values.get("经度")
        row["坐标系"] = values.get("坐标系") or LEGACY_DEFAULT_CRS
    rows.append(row)
    init_point(row, point_no=point_no, legacy_label=label)
    return point_view(row), ""


# ============================================================
# 旧页面写回（标签留存）
# ============================================================

def legacy_resubmission_guard(point_id: int, label: Any = None) -> dict[str, Any]:
    row = _point_by_id(point_id)
    if row is None:
        return {"接受": False, "拒绝": True, "原因": "点位不存在"}
    if row.get("_v2_survey_ids"):
        return {
            "接受": False,
            "拒绝": True,
            "原因": "点位已现场测绘，旧版占位标签不能改回或另建对象",
            "当前坐标身份": identity(int(row["id"])),
            "重送标签": str(label if label is not None else row.get("_v2_legacy_label", "")),
        }
    return {
        "接受": True,
        "拒绝": False,
        "原因": "点位未测绘，旧标签可按旧结构留存",
        "重送标签": str(label if label is not None else row.get("_v2_legacy_label", "")),
    }


def legacy_update(point_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str, bool]:
    """旧页面写回标签：幂等、不新建对象，已测绘点位拒绝覆盖。"""
    ensure_seeded()
    row = _point_by_id(point_id)
    if row is None:
        return None, f"采样点位 {point_id} 不存在", False
    label = values.get("点位坐标")
    guard = legacy_resubmission_guard(point_id, label)
    if guard["拒绝"]:
        return identity(point_id), guard["原因"], False

    if label is not None:
        row["_v2_legacy_label"] = str(label)
        row["点位坐标"] = str(label)
        parsed = parse_legacy_coordinate(row["_v2_legacy_label"])
        _apply_parse(row, parsed, "旧客户端留存标签")
        row["_v2_survey_ids"] = None
        row["_v2_survey_phase"] = None
    for field in ("采样深度", "监测指标", "采样频次", "负责人", "备注说明"):
        if values.get(field) is not None:
            row[field] = values[field]
    return identity(point_id), "旧页面标签已按旧结构保存", True
