# 海洋环境监测数据分析系统

海洋学家、监测工程师和数据分析师共同管理海洋监测站点，记录水质与生物多样性数据，分析生态环境变化趋势后按监测周期编制评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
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
| 站点登记 | `station_register` | 监测站点 | 站点编号、站点名称、所属海域 |
| 水质监测 | `water_quality` | 水质数据 | 监测站点、水温读数、盐度读数 |
| 浮游生物调查 | `plankton_survey` | 浮游生物记录 | 调查站点、网具型号、采样深度 |
| 底栖生物调查 | `benthos_survey` | 底栖生物记录 | 调查站点、底质类型、采样工具 |
| 沉积物分析 | `sediment_analysis` | 沉积物样品 | 采样站点、采样深度、粒度组成 |
| 营养盐监测 | `nutrient_monitor` | 营养盐数据 | 监测站点、硝酸盐浓度、磷酸盐浓度 |
| 赤潮预警 | `red_tide_alert` | 赤潮记录 | 发生海域、优势藻种、藻密度 |
| 海气观测 | `meteorological_obs` | 气象数据 | 观测站点、风速读数、风向数据 |
| 海流测量 | `current_measure` | 海流数据 | 测量站点、流速数据、流向数据 |
| 生物多样性评估 | `biodiversity_index` | 评估记录 | 评估区域、Shannon指数、Simpson指数 |
| 污染源排查 | `pollution_source` | 排查记录 | 排查区域、污染类型、疑似来源 |
| 栖息地制图 | `habitat_map` | 栖息地图层 | 图层名称、覆盖海域、底质类型 |
| 设备部署 | `equipment_deploy` | 设备记录 | 设备编号、设备类型、部署站点 |
| 数据校准 | `data_calibration` | 校准记录 | 仪器编号、校准项目、标准值 |
| 调查航次 | `research_voyage` | 航次档案 | 航次编号、调查海域、起止日期 |
| 模型模拟 | `model_simulation` | 模拟记录 | 模拟主题、模型类型、输入参数 |
| 评价报告 | `assessment_report` | 报告档案 | 报告标题、监测周期、评价海域 |
| 协作单位 | `cooperation_unit` | 协作档案 | 单位名称、协作内容、协作周期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 交接补件与航次结案回执（V-27 / net_8）

浮游生物调查的样品交接、未完成鉴定与航次结案之间新增了独立的「交接补件」链路：
前端入口为侧边栏 **交接补件**（`/handover`，航次详情 `/handover/voyage/:voyageNo`），
并在「调查航次」工作台嵌入交接回执面板、在「浮游生物调查」工作台提供入口；
后端领域逻辑在 `backend/app/services/handover.py`，路由在 `backend/app/routers/handover.py`，
状态持久化在工作台 SQLite 库的 `handover_state` 单文档表（与各模块同一数据库文件）。

业务不变量：

1. 航次编号精确匹配、航次隔离：V-27 与另一航次（如 V-26）的同号样品 `net_8` 是两条记录，
   另一航次同号样品只能在回执中列为「跨航次排除项」，不得用于本航次签收/结案/补件。
2. 一件样品至多一条现场签收记录；签收、结案、补件均按业务请求号幂等，
   重复提交或回包中断重放返回原记录，**一次签收永远只算一份样品**。
3. 鉴定更正补件绑定具体签收单，补件归属（接手人）强制取签收记录上的真实接手人；
   未签收样品不能报补件。
4. 结案回执是含样品去向、接手人、当轮计数和跨航次排除项的文书；
   「重新发出回执」只生成新回执文书（`kind=reissue`，带 `original_receipt_no`），计数仍来自唯一签收记录。
5. 时间线分别留痕 `on_site`（现场登记/签收时点）与 `land`（陆组报来/补入鉴定时点），
   结案后可在航次详情页复核；鉴定补入同时回写 `plankton_survey` 航次材料（状态→已鉴定）。

主要接口（主前缀 `/api/handover`，另挂 `/api/handover-supplement`、`/api/voyage-handover` 别名）：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /voyages` / `GET /voyages/{voyage_no}` | 航次交接列表 / 航次详情（样品、回执、补件、待办归属、时间线） |
| `GET /voyages/{voyage_no}/timeline` | 现场签收与陆上补入等时点的复核时间线 |
| `POST /samples` | 为航次登记浮游样品（同时在 plankton_survey 建航次材料行） |
| `POST /samples/{id}/sign`、`POST /sign` | 现场签收（按 id 或 航次+编号；幂等） |
| `POST /closures` | 船长提交结案，body 带 `voyage_no` 与客户端 `request_id`，返回结案回执 |
| `GET /closures/by-request/{request_id}` | 回包中断后凭原提交请求号查询原回执 |
| `GET /receipts/{receipt_no}`、`POST /receipts/{id}/reissue` | 按回执单号查询 / 重新发出回执 |
| `POST /supplements` | 陆组报来鉴定更正（绑定签收单、归属真实接手人、请求号幂等） |
| `POST /supplements/{id}/apply` | 继续处理鉴定，把更正补入航次材料并记录陆上补入时点 |
| `GET /invariants` | 计数/签收/回执一致性核对（当轮计入代码、跨航次排除、待办归属） |

V-27 验收路径：登记航次 V-27 → 登记 `net_8`、`net_9` 两份样品 → 只对 `net_8` 签收给真实接手人
（如陆上浮游鉴定组·林鉴定）→ 船长带请求号提交结案（当轮只计入 `net_8`，`net_9` 未签收不计，
V-26 的同号 `net_8` 被排除）→ 陆组报来 `net_8` 鉴定更正（未办鉴定归林鉴定）→
模拟回包中断后用同一请求号查询/重放取回原回执 → 重新打开 `/handover/voyage/V-27`
继续把补件鉴定补入浮游材料 → `GET /api/handover/invariants` 全部一致。

