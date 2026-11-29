"""v2 坐标上线场景演练：可独立运行，打印每一步的回执与核销结论。

运行：cd backend && .venv/bin/python tests/scenario_v2_demo.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402


def show(title: str, payload: object) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(payload, ensure_ascii=False, indent=1))


def main() -> None:
    from app.main import app

    client = TestClient(app)

    show("1. 用未定位旧点（海河-07）和已有正式坐标的点各加一笔检测", {
        "未定位旧点": client.post("/api/v2/water-quality", json={"values": {
            "点位编号": "SAMP-0007", "采样日期": "2026-11-29",
            "pH值": "7.1", "溶解氧": "6.4", "氨氮浓度": "0.32",
        }}).json()["entry"],
        "已有经纬度": client.post("/api/v2/water-quality", json={"values": {
            "点位编号": "SAMP-0008", "采样日期": "2026-11-29",
            "pH值": "7.3", "溶解氧": "6.6", "氨氮浓度": "0.28",
        }}).json()["entry"],
    })

    show("2. 旧页面再次提交：第二代任务仍绑定同一点位", client.post(
        "/api/v2/tasks",
        json={"values": {"客户端": "legacy", "点位编号": "SAMP-0007",
                         "点位坐标": "海河-07"}},
    ).json())
    show("2b. 旧页面同一任务号重复提交：幂等返回原任务，不另起任务", client.post(
        "/api/v2/tasks",
        json={"values": {"客户端": "legacy", "点位编号": "SAMP-0007",
                         "点位坐标": "海河-07", "任务编号": "TASK-2026-0001"}},
    ).json())

    show("3. 管理员办理迁移（批量）", client.post(
        "/api/v2/migrations", json={"values": {"办理人": "管理员", "迁移批次": "V2-GO-LIVE"}},
    ).json())

    detail = client.get("/api/v2/sample-points/7").json()
    show("4. 两处详情页校对坐标身份与原回执", {
        "v2 详情": {
            key: detail.get(key) for key in
            ("点位编号", "坐标状态", "纬度", "经度", "坐标系",
             "采用测绘编号", "迁移回执编号", "坐标身份指纹")
        },
        "旧页面详情": {
            key: value for key, value in client.get("/api/v2/sample-points/7/legacy").json().items()
            if key in ("点位坐标", "点位编号", "身份指纹")
        },
        "登记员查回执": client.get(
            "/api/v2/migrations", params={"point_no": "SAMP-0007"}
        ).json()["items"],
        "回执核对": client.post(f"/api/v2/migrations/{detail['迁移回执编号']}/verify").json(),
    })

    show("5. 旧标签重送能否覆盖已测点", client.post(
        "/api/v2/sample-points/7/legacy", json={"values": {"点位坐标": "海河-07"}},
    ).json())

    show("6. 切换期间从同一原任务申请到点", client.post(
        "/api/v2/tasks/TASK-2026-0001/arrivals",
        json={"values": {"客户端": "v2", "原任务编号": "TASK-2026-0001",
                         "纬度": 39.1399, "经度": 117.1999}},
    ).json())

    show("7. 新版向新址请求派船", client.post(
        "/api/v2/dispatches", json={"values": {"点位编号": "SAMP-0007", "备注": "v2 上线后向新址派船"}},
    ).json())

    show("8. 复核旧任务航迹与未采位置", client.get("/api/v2/tasks/TASK-2026-0001/reconcile").json())

    show("9. 历史检测按原采样点编号复核", [
        client.get("/api/v2/water-quality/1/reconcile").json(),
        client.get("/api/v2/water-quality/7/reconcile").json(),
        client.get("/api/v2/water-quality/8/reconcile").json(),
    ])


if __name__ == "__main__":
    main()
