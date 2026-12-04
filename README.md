# 考古发掘资料管理系统

考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。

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
| 遗址登记 | `site_register` | 遗址档案 | 遗址编号、遗址名称、所属年代 |
| 探方布设 | `trench_layout` | 探方档案 | 探方编号、所属遗址、边长尺寸 |
| 地层记录 | `stratum_record` | 地层档案 | 所属探方、层位编号、土层描述 |
| 遗物登记 | `artifact_register` | 遗物档案 | 遗物编号、出土地点、出土层位 |
| 遗迹记录 | `feature_record` | 遗迹档案 | 遗迹编号、所属探方、遗迹类型 |
| 摄影记录 | `photography_log` | 照片档案 | 拍摄对象、拍摄类型、拍摄角度 |
| 绘图档案 | `drawing_archive` | 绘图记录 | 绘图编号、绘图对象、绘图类型 |
| 土样采集 | `soil_sample_tag` | 土样档案 | 样品编号、取样探方、取样层位 |
| 测年鉴定 | `dating_test` | 测年记录 | 送检样品、测年方法、测年结果 |
| 文物修复 | `restoration_record` | 修复档案 | 修复对象、病害类型、修复方法 |
| 保存环境 | `conservation_env` | 环境记录 | 保存空间、温度读数、湿度读数 |
| 陶器类型学 | `ceramic_typology` | 类型记录 | 器物编号、器型类型、纹饰描述 |
| 发掘日志 | `daily_journal` | 日志档案 | 发掘日期、所属探方、工作内容 |
| 测绘记录 | `survey_mapping` | 测绘数据 | 测绘对象、测绘方法、控制点数量 |
| 田野报告 | `field_report` | 报告档案 | 报告编号、所属遗址、报告章节 |
| 学术论文 | `academic_paper` | 论文档案 | 论文标题、研究遗址、作者团队 |
| 合作团队 | `cooperation_team` | 团队档案 | 团队名称、所属机构、参与人员 |
| 公众传播 | `public_outreach` | 传播资料 | 资料名称、传播主题、目标受众 |

## 归档图件清册与完挖归档（FEAT-3326）

遗迹媒体概览与探方概览中重复的“按遗迹编号匹配照片/图件”逻辑已收敛到
`backend/app/services/archive_manifest.py` 的共用清册装配：

- 匹配口径不变：`摄影记录.拍摄对象 == 遗迹编号`、`绘图档案.绘图对象 == 遗迹编号`；
  遗迹详情投影（`/api/feature-media/{id}`）、探方计数（`/api/trench-overview/{id}`）
  与各模块 CSV 导出表头/原字段保持不变（回归测试见 `backend/tests/test_feat_3326_archive.py`）。
- 清册以图件**原编号**（`绘图编号`，兼容 `原编号`）为归档对象身份与去重覆盖键，
  同一探方下不同遗迹、不同原编号的图件逐件区分；每件带 `review_state`
  （`approved` 已审核/核准、`pending` 须补核、`rejected` 退回）。

接口：

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/archive-manifest/trench/{trench_id}` | 探方当前实时归档图件清册（含 `drawings`/`approved_drawings`/`pending_verification`/`checklist`/`complete`） |
| `GET /api/archive-manifest/feature/{feature_id}` | 单个遗迹自己的归档范围清册 |
| `GET /api/archive-manifest?trench_id=` / `&feature_code=` | 同上的查询参数形式（另有 `archive_manifest` 下划线别名） |
| `POST /api/archive-completions` | 提交完挖归档，体含 `completion_no`（完挖号，兼容中文键 `完挖号`）与 `trench_id`/`trench_code` 或 `feature_id`/`feature_code` |
| `POST /api/trench-layout/{trench_id}/archive-completion` | 探方维度提交（完挖号在请求体） |
| `GET /api/archive-completions/{completion_no}` | 取回第一次的归档回执与封存清册快照 |
| `GET /api/trench-layout/{trench_id}/archive-completion?completion_no=` | 按完挖号取回执，缺省取该探方最近一次 |

幂等规则：完挖号是幂等键。首次提交按当时清册生成快照与回执（含
`manifest_hash`、采用原编号清单、已审核/须补核分组）并持久化到
`archive_completions` 表；回包中断后用原完挖号重试返回同一份回执与快照
（响应 `replayed: true`），期间补报的图不会进入首次清册、不会另造验收；
同一完挖号用于不同归档范围会返回 `ok: false` 冲突。提交前补入的核准图件
会进入当次快照，封存清册与提交前实时所见逐件一致。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
