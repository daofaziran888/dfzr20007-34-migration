# 水域生态治理调度平台

环保专员、检测员和治理队长共同管理水体监测、排污溯源与生态修复，确保每一段水域从监测预警到治理验收全程闭环。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
# 场景演练：v2 上线后的迁移、回执、到点与派船
.venv/bin/python tests/scenario_v2_demo.py
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 水体登记 | `water_body` | 水域名录 | 水域名称、水域类型、所属流域 |
| 采样布点 | `sample_point` | 采样点位 | 点位坐标、采样深度、监测指标 |
| 水质检测 | `water_quality` | 检测记录 | 采样日期、pH值、溶解氧 |
| 预警规则 | `alert_rule` | 规则配置 | 指标名称、预警阈值、触发等级 |
| 预警事件 | `alert_event` | 预警通知 | 超标指标、实测数值、所属水域 |
| 排污溯源 | `pollution_src` | 污染源 | 污染源名称、排放口位置、主要污染物 |
| 排放记录 | `discharge_rec` | 排放档案 | 排放时段、排放总量、浓度均值 |
| 督办整改 | `rectify_order` | 督办单 | 污染问题、责任单位、整改期限 |
| 整改进展 | `rectify_prog` | 进展记录 | 对应督办、进展描述、附件材料 |
| 生态修复 | `eco_restore` | 修复项目 | 修复水域、修复方案、植被恢复 |
| 修复验收 | `restore_check` | 验收报告 | 验收日期、水质复测、植被覆盖率 |
| 巡河记录 | `river_patrol` | 巡河日志 | 巡河日期、巡查河段、发现问题 |
| 监测站点 | `monitor_stn` | 站点设备 | 站点名称、设备型号、安装日期 |
| 藻华防控 | `algae_ctrl` | 防控记录 | 爆发水域、藻类密度、打捞数量 |
| 底泥治理 | `sediment` | 清淤工程 | 清淤河段、淤泥厚度、清淤方量 |
| 湿地保护 | `wetland` | 湿地档案 | 湿地名称、湿地面积、保护等级 |
| 执法案件 | `justice_case` | 案件卷宗 | 案由描述、当事人、处罚依据 |
| 公众举报 | `public_report` | 举报记录 | 举报内容、举报人联系、受理日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，用于承载各模块的业务规则。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 采样点位 v2 坐标接口

旧页面的 `sample_point` 资源与字段保持不变（`点位坐标` 仍是留存标签），
v2 坐标能力挂在 `/api/v2` 下，迁移数据不新增业务模块。

| 接口 | 说明 |
| --- | --- |
| `GET /api/v2/sample-points` | 点位 v2 视图：经纬度、坐标系、坐标状态、身份指纹 |
| `GET /api/v2/sample-points/{id}` | 点位详情，含迁移回执、现场测绘和旧页面详情 |
| `POST /api/v2/sample-points/{id}/migrate` | 办理单点迁移，幂等，返回迁移回执 |
| `POST /api/v2/migrations` | 批量办理迁移（管理员） |
| `GET /api/v2/migrations?point_no=` | 登记员查询点位迁移回执 |
| `POST /api/v2/migrations/{回执编号}/verify` | 重复核对回执（重算核对码并累计复核次数） |
| `GET/POST /api/v2/sample-points/{id}/legacy` | 旧页面按旧结构读取/留存标签 |
| `GET/POST /api/v2/sample-points/{id}/surveys` | 现场测绘（迁址前/迁址后，需现场签收） |
| `POST /api/v2/sample-points/{id}/surveys/adopt` | 采纳某次测绘并刷新回执 |
| `GET /api/v2/sample-points/{id}/deployment-eligibility` | 坐标能否用于新布点 |
| `POST /api/v2/tasks` | 旧页面/v2 提交采样任务，按点位编号绑定同一对象 |
| `POST /api/v2/tasks/{原任务编号}/arrivals` | 到点回执记在原任务上 |
| `GET /api/v2/tasks/{任务编号}/reconcile` | 复核航迹按哪次测绘核销、未采位置是否再派 |
| `POST /api/v2/dispatches` | 新版向新址派船（必须采纳迁址后测绘） |
| `POST /api/v2/water-quality` | 按迁移回执登记检测，记录采样时坐标状态 |
| `GET /api/v2/water-quality/{id}/reconcile` | 历史检测按原采样点编号复核 |

迁移规则：

- `N31.42 E120.22` 一类旧坐标串会严格解析并折算为经纬度，未注明坐标系按 WGS84。
- `海河-07` 一类占位标签记为「未定位」，不推算经纬度。
- 越界或无法严格解析的数值记为「校验失败」，不折算成有效经纬度。
- 已现场测绘的点位不会被旧版标签覆盖，也不会因标签重送另建对象。
- 同一「点位编号」在旧页面与 v2 中始终指向同一个采样点（可用身份指纹比对）。
- 现场测绘需迁址前、迁址后各一次且均有现场签收，两点相距约一百米；
  回执记录采用哪次测绘，核对码可重复校验。
