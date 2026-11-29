"""采样点位 v2 坐标接口测试：迁移、现场测绘、回执、任务/派船与水质复核。"""
from __future__ import annotations


def test_placeholder_point_stays_unlocated(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    row = pc._point_by_no("SAMP-0007")
    view = pc.point_view(row)
    assert view["坐标状态"] == pc.STATUS_UNLOCATED
    assert view["纬度"] is None and view["经度"] is None
    assert view["原始坐标标签"] == "海河-07"


def test_existing_coordinate_point_is_located(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    view = pc.point_view(pc._point_by_no("SAMP-0008"))
    assert view["坐标状态"] == pc.STATUS_EXISTING
    assert (view["纬度"], view["经度"]) == (45.75, 126.62)


def test_invalid_coordinate_never_becomes_valid(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    row = pc._point_by_no("SAMP-0005")
    pc.legacy_update(int(row["id"]), {"点位坐标": "N95.00 E120.00"})
    view = pc.point_view(row)
    assert view["坐标状态"] == pc.STATUS_INVALID
    assert view["纬度"] is None and view["经度"] is None
    receipt = pc.migrate_point(int(row["id"]))
    assert receipt["坐标状态"] == pc.STATUS_INVALID
    assert pc.deployment_eligibility(int(row["id"]))["可用于新布点"] is False


def test_migration_receipt_is_idempotent_and_verifiable(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    first = pc.migrate_point(8)
    again = pc.migrate_point(8)
    assert first["回执编号"] == again["回执编号"]
    result = pc.verify_receipt(first["回执编号"])
    assert result["核对通过"] is True
    assert result["复核次数"] == 1
    assert pc.verify_receipt(first["回执编号"])["复核次数"] == 2


def test_survey_pair_distance_and_adoption(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    row = pc._point_by_no("SAMP-0007")
    before, after = pc.list_surveys(int(row["id"]))
    assert before["阶段"] == "迁址前" and after["阶段"] == "迁址后"
    assert 80 <= after["配对距离米"] <= 120
    receipt = pc.migrate_point(int(row["id"]))
    assert receipt["坐标状态"] == pc.STATUS_SURVEYED
    assert receipt["采用测绘编号"] == after["测绘编号"]
    assert receipt["旧坐标标签"] == "海河-07"


def test_survey_requires_signoff_and_no_duplicate_phase(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    row = pc._point_by_no("SAMP-0007")
    entry, error = pc.submit_survey(int(row["id"]),
                                    {"阶段": "迁址后", "纬度": 39.14, "经度": 117.2})
    assert entry is None and "现场签收" in error
    entry, error = pc.submit_survey(int(row["id"]), {
        "阶段": "迁址前", "纬度": 39.14, "经度": 117.2, "现场签收人": "测绘队"})
    assert entry is None and "重复提交不覆盖" in error


def test_legacy_label_cannot_overwrite_surveyed_point(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    pc.migrate_point(7)
    before = pc.identity(7)
    entry, _message, accepted = pc.legacy_update(7, {"点位坐标": "海河-99"})
    assert accepted is False
    after = pc.identity(7)
    assert before["身份指纹"] == after["身份指纹"]
    assert (after["纬度"], after["经度"]) == (before["纬度"], before["经度"])


def test_same_point_number_same_identity_across_clients(store):
    from app.services import point_coordinates as pc
    from app.services import point_tasks as pt
    pc.ensure_seeded()
    legacy, _ = pt.create_task({"客户端": "legacy", "点位编号": "SAMP-0007"})
    modern, _ = pt.create_task({"客户端": "v2", "点位编号": "SAMP-0007"})
    assert legacy["点位身份指纹"] == modern["点位身份指纹"]
    bad, error = pt.create_task({"客户端": "legacy", "点位编号": "海河-07"})
    assert bad is None and "不能新建对象" in error


def test_duplicate_task_submission_is_idempotent(store):
    from app.services import point_coordinates as pc
    from app.services import point_tasks as pt
    pc.ensure_seeded()
    first, _ = pt.create_task({"客户端": "legacy", "点位编号": "SAMP-0007", "任务编号": "TASK-2026-0001"})
    again, error = pt.create_task({"客户端": "legacy", "点位编号": "SAMP-0007", "任务编号": "TASK-2026-0001"})
    assert error == "" and again["任务编号"] == first["任务编号"]
    assert len(pt.list_tasks("SAMP-0007")) == 1
    conflict, message = pt.create_task({"客户端": "legacy", "点位编号": "SAMP-0008", "任务编号": "TASK-2026-0001"})
    assert conflict is None and "另一个对象" in message


def test_arrival_stays_on_original_task(store):
    from app.services import point_coordinates as pc
    from app.services import point_tasks as pt
    pc.ensure_seeded()
    arrival, error = pt.record_arrival("TASK-2026-0001", {"客户端": "v2"})
    assert error == "" and arrival["任务编号"] == "TASK-2026-0001"
    duplicate, message = pt.record_arrival("TASK-2026-0001", {"客户端": "v2"})
    assert duplicate is None and "重复到点" in message
    missing, message = pt.record_arrival("TASK-NOPE", {"客户端": "v2"})
    assert missing is None and "不能凭新编号另起任务" in message
    retarget, message = pt.record_arrival(
        "TASK-2026-0002", {"客户端": "v2", "原任务编号": "TASK-2026-0001"})
    assert retarget is None and "不能改写" in message


def test_route_closed_against_pre_move_survey(store):
    from app.services import point_coordinates as pc
    from app.services import point_tasks as pt
    pc.ensure_seeded()
    result = pt.reconcile_task("TASK-2026-0001")
    closure = result["航迹核销"]
    assert closure["核销阶段"] == "迁址前"
    assert closure["端点距测绘点米"] <= pt.ENDPOINT_TOLERANCE_M


def test_dispatch_to_new_address_requires_post_move_survey(store):
    from app.services import point_coordinates as pc
    from app.services import point_tasks as pt
    pc.ensure_seeded()
    blocked, error = pt.request_dispatch({"点位编号": "SAMP-0007"})
    assert blocked is None and "迁移回执" in error or "新布点" in error

    pc.migrate_point(7)
    dispatch, error = pt.request_dispatch({"点位编号": "SAMP-0007"})
    assert error == ""
    assert dispatch["派往阶段"] == "迁址后"
    again, message = pt.request_dispatch({"点位编号": "SAMP-0007"})
    assert again is None and "不重复派船" in message


def test_dispatch_need_after_old_trip_and_dispatch(store):
    from app.services import point_coordinates as pc
    from app.services import point_tasks as pt
    pc.ensure_seeded()
    assert pt.dispatch_need(7)["需要再派"] is True
    pc.migrate_point(7)
    assert pt.dispatch_need(7)["需要再派"] is True  # 尚未派船
    pt.request_dispatch({"点位编号": "SAMP-0007"})
    assert pt.dispatch_need(7)["需要再派"] is False


def test_quality_uses_receipt_and_history_reconciles(store):
    from app.services import point_coordinates as pc
    pc.ensure_seeded()
    record, error = pc.create_quality_record({
        "点位编号": "SAMP-0007", "采样日期": "2026-11-29",
        "pH值": "7.1", "溶解氧": "6.4",
    })
    assert error == "" and record["_coord_eligible_for_new_point"] is False
    pc.migrate_point(7)
    result = pc.reconcile_quality(int(record["id"]))
    assert result["历史检测可复核"] is True
    assert result["回执核对通过"] is True
    assert result["坐标可用于新布点"] is True

    # 历史检测仍能用原采样点编号复核。
    historical = next(r for r in store.rows("water_quality") if r["id"] == 1)
    assert pc.reconcile_quality(int(historical["id"]))["历史检测可复核"] is True


def test_v2_http_endpoints(client):
    assert client.get("/api/v2/sample-points").json()["total"] >= 7

    response = client.post("/api/v2/sample-points/7/migrate")
    assert response.status_code == 200
    receipt = response.json()["entry"]
    assert receipt["采用测绘编号"]

    detail = client.get("/api/v2/sample-points/7").json()
    assert detail["坐标状态"] == "已定位（现场测绘）"
    assert detail["旧页面详情"]["点位坐标"] == "海河-07"
    assert detail["迁移回执"]

    verify = client.post(f"/api/v2/migrations/{receipt['回执编号']}/verify").json()
    assert verify["核对通过"] is True

    dispatch = client.post("/api/v2/dispatches", json={"values": {"点位编号": "SAMP-0007"}})
    assert dispatch.json()["ok"] is True
    reconcile = client.get("/api/v2/tasks/TASK-2026-0001/reconcile").json()
    assert reconcile["航迹核销"]["核销阶段"] == "迁址前"


def test_legacy_endpoint_keeps_label_structure(client):
    detail = client.get("/api/v2/sample-points/7/legacy").json()
    assert detail["点位坐标"] == "海河-07"
    assert "id" in detail and "status" in detail
    assert detail["_v2"]["坐标状态"] == "未定位"

    response = client.post("/api/v2/sample-points/7/legacy",
                           json={"values": {"点位坐标": "海河-07"}})
    assert response.json()["accepted"] is True
