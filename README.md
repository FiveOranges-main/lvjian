# 旅笺 · 基于大语言模型的旅游行程规划智能体

本科毕业设计（软件工程）配套系统实现。技术路线为「模型负责理解与生成、规则负责校验与约束」：大语言模型通过函数调用完成需求抽取、工具调用、选点与排序；通勤取值、时刻推演与规则校验全部由代码完成，从而保证行程的时空可执行性。

## 核心设计

- **自然语言是唯一交互方式**：提需求、回答追问、确认、改需求、改行程、问原因、回退旧版都只说一句话，统一走 `POST /api/chat`；模型先判断意图，代码再执行与校验。界面不提供表单式编辑控件，按钮只承担导出、切换视图、打开地图等输出类动作。
- **三段式界面**：首次进入只有起笔页上的一个输入框；发送后进入居中的对谈态；确认排好后行记纸页推入（移动端从底部上滑），可随时收起/展开。
- **账号与历史会话**：支持用户名密码注册登录、游客旧笺登录后自动认领；个人中心管理资料与偏好、旧笺（历史会话的搜索/置顶/重命名/删除）、收藏、足迹印章与账户安全（改密/清空历史/注销）。
- **纸墨与夜航主题**：默认纸墨配色，可切换深色“夜航”主题，偏好保存在浏览器本地。
- **职责分离**：模型只输出每日选点与顺序（且只能引用工具返回的地点编号），代码负责取通勤、推时刻、做校验。
- **单一可信源**：地点信息只能来自工具检索结果，模型不开放自由填写地名，R0 规则兜底防幻觉。
- **生成—校验—重排闭环**：`build_timeline` 推演时刻 → R0~R5 六条规则校验 → 违规信息回传模型；已通过校验的日期由代码冻结，只重排违规当天，最多 3 轮。
- **多轮对话与确认门**：关键字段缺失时主动追问（一次最多两问），生成前复述需求，用户用自然语言确认后才进入规划。
- **版本与旧笺**：每次修改留存一稿，支持“用回上一版 / 用回第 N 稿”，刷新页面自动恢复会话与当前方案。
- **硬约束筛选**：预算、出行半径、营业状态在候选阶段由代码过滤；某处是否值得去仍由模型判断。
- **时刻顺延**：营业时间支持多时段，超出当前时段时顺延到下一个可用窗口；当日 9 小时上限进入 R2 校验闭环。
- **纸张手记式界面**：纸墨底色、朱印与细线排版；行记支持“带走这一页”——移动端自适应的离线单文件 HTML、A4 打印/PDF 样式、`.ics` 日历与纯文字复制。
- **地图可视化**：配置浏览器端高德 Key 后按天打点与连线；未配置时自动降级为文字路线，并提供高德地图打开与当日路线导航链接。
- **开箱即用**：内置 Mock 大模型与 Mock 高德数据，无需任何 API Key 即可跑通完整链路；配置真实 Key 后可切换到真实数据。

## 目录结构

```
travel_agent/
├── app/
│   ├── config.py          # 配置管理
│   ├── models/            # Pydantic 数据模型（需求草稿 / 需求 / 地点 / 行程）
│   ├── cache/             # 参数哈希 + TTL + 落盘缓存
│   ├── tools/             # 工具层：高德封装 / Mock 数据 / 预处理 / 注册中心
│   ├── core/              # 核心层：LLM客户端 / Prompt / 硬筛选 / 指令解析 / 时刻推演 / 校验 / 编排
│   ├── db/                # 数据库层：6 张表的 ORM 模型
│   ├── api/               # FastAPI 路由
│   └── main.py            # 应用入口
├── static/                # 前端（原生 HTML/CSS/JS，无需构建）
├── tests/                 # 单元测试（R0~R5 / 时刻推演 / 预处理）
├── requirements.txt
├── .env.example
└── README.md
```

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. （可选）复制配置；默认即为 Mock 模式，可直接跳过
cp .env.example .env

# 3. 启动服务
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 4. 浏览器访问
http://127.0.0.1:8000
```

在页面输入需求后按提示回答追问，用一句“就这样排”确认即可生成；之后可以直接说“第二天少去一个景点”“把预算改成 1200”“为什么第二天这么早出发”“用回上一版”。生成后可在行程、路线、预订三个视图间切换，也可通过“带走这一页”导出离线网页、打印为 PDF、加入手机日历或复制文字。

## 切换到真实接口

在项目根目录创建 `.env`（已被 `.gitignore` 忽略，不会提交到仓库）：

```ini
# 通义千问 OpenAI 兼容接口示例；任意兼容 OpenAI 的服务均可
USE_MOCK_LLM=false
LLM_API_KEY=你的密钥
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen-plus

USE_MOCK_AMAP=false
AMAP_KEY=你的高德Web服务Key
AMAP_JS_KEY=你的高德浏览器端Key           # 可选，仅用于路线页地图打点
DATABASE_URL=mysql+pymysql://user:pass@host:3306/travel_agent
```

说明：
- 真实模型要求返回合法 JSON；项目已兼容 markdown 代码块包裹、字段返回 `null` 等情况，并在模型漏调某类工具时自动补齐景点/餐饮/住宿候选。
- 规划阶段会强制关闭工具调用、改为 JSON 输出，避免模型反复调工具导致选点为空。
- 高德 Web 服务 Key 可用于地点检索、地理编码与天气；驾驶/步行路线解析 `route.paths`，公交/骑行接口若当前 Key 不可用会按距离与速度估算通勤时长，不打断规划。
- 浏览器地图需要单独申请「Web端(JS API)」Key；未配置 `AMAP_JS_KEY` 时路线页自动降级为文字路线与高德导航链接。

## 主要接口

| 接口 | 说明 |
|---|---|
| `POST /api/auth/register` / `login` / `logout` | 注册、登录、退出；登录注册时自动认领当前浏览器的游客旧笺 |
| `GET /api/auth/me` / `POST /api/auth/password` / `POST /api/me/delete` | 当前账号、修改密码、注销账号 |
| `PUT /api/me/profile` | 修改昵称、小印、常住城市与默认出行偏好 |
| `POST /api/chat` | 统一自然语言入口：确认、改需求、调行程、解释原因、回退版本 |
| `GET /api/chat/session/{session_id}` | 恢复会话：对话记录、当前方案与旧笺列表 |
| `GET /api/sessions` / `PATCH /api/sessions/{id}` / `DELETE /api/sessions/{id}` | 旧笺列表与搜索、重命名/置顶、删除 |
| `DELETE /api/me/sessions` | 清空当前账号全部旧笺与稿次 |
| `POST` / `DELETE /api/plan/{plan_id}/favorite`、`GET /api/me/favorites` | 收藏与取消收藏、收藏列表 |
| `GET /api/me/footprint` | 足迹统计与城市印章数据 |
| `GET /api/plan/{plan_id}` | 查询指定版本方案 |
| `GET /api/plan/{plan_id}/geojson` | 地图打点所需的精简坐标 |
| `GET /api/plan/{plan_id}/hotels` | 住宿推荐 |
| `GET /api/history/{session_id}` | 会话内方案版本摘要 |
| `GET /api/config` | 前端公开配置（浏览器端地图 Key） |
| `POST /api/dialog/start` / `reply` / `confirm` | 旧版多轮对话接口（保留兼容） |
| `POST /api/plan` / `POST /api/plan/quick` / `POST /api/plan/{id}/adjust` | 旧版直接生成与调整接口（保留兼容） |

> 游客模式：前端会在本地生成 `X-Guest-Key` 请求头用于隔离每位未登录访客的旧笺；登录后这些会话会自动并入账号。

## 运行测试

```bash
cd travel_agent
python -m pytest tests/ -v
```

## 与开题报告的对应关系

| 开题报告研究内容 | 代码位置 |
|---|---|
| 1. 对话式需求理解与结构化约束抽取 | `app/core/llm.py`、`app/core/prompts.py`、`app/core/orchestrator.py` |
| 2. 数据预处理与工具封装 | `app/tools/preprocessor.py`、`app/tools/`、`app/cache/` |
| 3. 行程生成、约束校验与冲突重排 | `app/core/filter.py`、`app/core/timeline.py`、`app/core/validator.py`、`app/core/orchestrator.py` |
| 4. 系统实现（三层架构、6张表） | `app/db/`、`app/api/`、`static/` |
