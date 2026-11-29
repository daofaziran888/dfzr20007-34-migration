"""采样布点领域服务：旧页面按原字段和状态办理存量点位。

v2 坐标迁移不改变这里的字段结构：旧页面读到的「点位坐标」仍是留存标签，
水质检测等已完成记录仍按原采样点编号关联。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class SamplePointService(BaseModuleService):
    MODULE = "sample_point"
    ENTITY = "采样点位"
    OPERATION_TERM = "确认点位"
    LIST_FIELDS = ["点位坐标", "采样深度", "监测指标", "采样频次", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["点位坐标", "采样深度", "监测指标"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认点位": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """旧页面登记点位：已有同一点位编号时不得另建对象。"""
        point_no = str(values.get("点位编号") or "").strip()
        if point_no:
            from app.services.point_coordinates import ensure_seeded, _point_by_no
            ensure_seeded()
            if _point_by_no(point_no) is not None:
                return None, [f"点位编号 {point_no} 已存在，不得另建采样点对象"]
        return super().create_entry(values)
