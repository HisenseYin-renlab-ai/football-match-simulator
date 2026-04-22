# 足球比赛模拟系统 — 测试与验收文档

> **配套文档**：[DESIGN.md](./DESIGN.md)
> **用途**：逐阶段验证任务完成度。每个检查点有明确的 pass/fail 标准；失败时通过 `/loop` 和 `/verify` 让 Claude Code 自动反复修复，直到全部通过。

---

## 📋 如何使用本文档

### 正向流程
1. 开发完一个阶段（例如 P1 预测引擎）
2. 在本文档中找到对应阶段的 **Checklist**
3. 按顺序执行每个检查项的 **执行命令**
4. 所有项✅即视为该阶段完成

### 失败自动恢复（关键！）
- 单项失败：复制该项的 **🔁 修复指令**，粘贴到 Claude Code 对话框执行
- 多项失败或阶段全量重跑：运行该阶段末尾的 **`/loop` 批量修复命令**
- 前端视觉类检查：使用 **`/verify`** skill 自动浏览器验证

---

## 🧪 测试命令速查

```bash
# 后端
cd backend && pytest tests/                   # 单元测试
curl -X POST http://localhost:8000/predict \  # 预测接口冒烟
  -H "Content-Type: application/json" \
  -d @tests/fixtures/ned_vs_esp_2014.json

# 前端
cd frontend && npm run test                   # 单元测试
cd frontend && npm run dev                    # 启动开发服务器

# 数据库
sqlite3 backend/db.sqlite ".tables"           # 查看表
sqlite3 backend/db.sqlite "SELECT COUNT(*) FROM players WHERE team_id IN (SELECT id FROM teams WHERE country_code IN ('NED','ESP'));"
```

---

# 📊 P0 — 数据层验收

**目标**：爬虫能抓到 2014 世界杯核心数据并持久化到 SQLite。

## P0 Checklist

| # | 检查项 | 执行命令 | 通过标准 |
|---|--------|----------|---------|
| 0.1 | 数据库文件存在 | `ls -la backend/db.sqlite` | 文件存在且非空 |
| 0.2 | 四张表都创建了 | `sqlite3 backend/db.sqlite ".tables"` | 输出包含 `teams`, `players`, `coaches`, `matches` |
| 0.3 | 荷兰 & 西班牙球队记录存在 | `sqlite3 backend/db.sqlite "SELECT name, elo_rating FROM teams WHERE country_code IN ('NED','ESP');"` | 返回两行，Elo 评分非 NULL |
| 0.4 | 两队 2014 年花名册完整 | `sqlite3 backend/db.sqlite "SELECT team_id, COUNT(*) FROM players GROUP BY team_id;"` | 每队 ≥ 23 人 |
| 0.5 | 核心球员属性齐全 | `sqlite3 backend/db.sqlite "SELECT full_name, pace, shooting, passing FROM players WHERE full_name IN ('Robin van Persie','Arjen Robben','Xavi Hernandez','Iker Casillas');"` | 四行全部返回，6 项 FIFA 属性均非 NULL |
| 0.6 | 球员照片 URL 已填充 | `sqlite3 backend/db.sqlite "SELECT COUNT(*) FROM players WHERE photo_url IS NOT NULL;"` | ≥ 40（两队核心球员） |
| 0.7 | 教练记录存在 | `sqlite3 backend/db.sqlite "SELECT name, preferred_formation FROM coaches WHERE team_id IN (SELECT id FROM teams WHERE country_code IN ('NED','ESP'));"` | 范加尔 5-3-2、德尔博斯克 4-3-3 |
| 0.8 | 历史比赛数据 | `sqlite3 backend/db.sqlite "SELECT COUNT(*) FROM matches WHERE competition LIKE '%2014%' OR date < '2014-06-13';"` | ≥ 50 场（用于 Dixon-Coles 拟合） |
| 0.9 | 爬虫幂等 | 重跑爬虫脚本 | 数据不重复，`UPDATE` 而非 `INSERT` 新行 |
| 0.10 | 反爬降级 | `python scripts/test_scraper_resilience.py` | 触发 429 时自动退避，不崩溃 |

### 🔁 P0 单项修复指令模板

```
检查 TEST.md P0 第 X 项。当前状态：[粘贴实际输出]。请定位失败原因并修复对应的爬虫/schema 代码，修复后重跑检查命令直到通过。
```

### 🔄 P0 批量修复（`/loop`）

```
/loop 10m 运行 TEST.md 中 P0 的全部 10 个检查项，记录失败项；对每个失败项读取相关代码（backend/app/scrapers/）定位问题并修复；修复后重跑该项。直到 10 项全部通过才停止循环。
```

---

# 🧮 P1 — 预测引擎验收

**目标**：FastAPI `/predict` 能为任意两队返回合法的事件时间轴。

## P1 Checklist

| # | 检查项 | 执行命令 | 通过标准 |
|---|--------|----------|---------|
| 1.1 | 服务能启动 | `cd backend && uvicorn app.main:app --reload` | 无 import 错误，监听 8000 端口 |
| 1.2 | Swagger 可访问 | `curl http://localhost:8000/docs` | 返回 HTML，包含 `/predict` |
| 1.3 | 基础预测能跑通 | `curl -X POST http://localhost:8000/predict -H 'Content-Type: application/json' -d '{"home_team_id":1,"away_team_id":2}'` | HTTP 200，JSON 含 `final_score`、`timeline` |
| 1.4 | 响应结构符合契约 | `python tests/validate_api_schema.py` | 字段名、类型与 DESIGN.md §API 契约完全一致 |
| 1.5 | Dixon-Coles 采样合理 | `python tests/dc_sanity.py`（运行 1000 次荷 vs 西预测，统计比分分布） | 5-1 概率在 2%-8% 之间；最高频比分应为 1-1 或 2-1 |
| 1.6 | 事件时间轴完整 | 从 1.3 的响应中检查 timeline | 进球数 = final_score 总和；射门事件 ≥ 总进球数的 3 倍 |
| 1.7 | 进球者权重符合属性 | 跑 100 次荷 vs 西预测，统计进球者 | 范佩西 + 罗本合计 ≥ 50% 荷兰进球 |
| 1.8 | 阵型推断正确 | 从 1.3 响应中检查 `lineups.formation` | 荷兰=5-3-2，西班牙=4-3-3（与 coaches 表一致） |
| 1.9 | 换人时间合理 | 从 timeline 中提取 substitution 事件 | 首次换人 ≥ 第 45 分钟；所有换人 ≤ 第 90 分钟 |
| 1.10 | 性能 | `time curl ...` | 单次预测响应 < 500ms |
| 1.11 | 幂等与多样性 | 连续 10 次同样输入 | 每次结果不完全相同（有随机性），但最终比分分布稳定 |
| 1.12 | 单元测试覆盖 | `cd backend && pytest --cov=app.predict` | 覆盖率 ≥ 80% |

### 🔁 P1 单项修复指令模板

```
检查 TEST.md P1 第 X 项。执行命令：[命令]。实际输出：[粘贴]。请定位 backend/app/predict/ 下的代码问题并修复，修复后重跑。
```

### 🔄 P1 批量修复（`/loop`）

```
/loop 15m 依次运行 TEST.md P1 的 12 个检查项。失败项：读取 backend/app/predict/ 相关代码和测试文件，定位问题并修复。修复后重跑该项。直到 12 项全通过才停止循环。每轮循环开始时汇报进度（通过 X/12）。
```

---

# 🎨 P2 — 2D 原型验收

**目标**：用 Canvas 俯视图播放 P1 产出的事件流，验证数据契约正确。

## P2 Checklist

| # | 检查项 | 执行命令 / 方式 | 通过标准 |
|---|--------|---------|---------|
| 2.1 | 前端能启动 | `cd frontend && npm run dev` | 浏览器访问 `http://localhost:3000` 无红屏 |
| 2.2 | 球队选择 UI | `/verify` 打开首页 | 能看到两个下拉菜单，可选荷兰、西班牙 |
| 2.3 | 点击"开始模拟"触发 API | 浏览器 Network 面板 | 有 `POST /predict` 请求，状态 200 |
| 2.4 | 2D 球场渲染 | `/verify` 截图 | Canvas 画出绿色球场 + 白色边线 + 中圈 |
| 2.5 | 22 个球员在场 | 视觉检查 | 能看到两组不同颜色圆点，各 11 个 |
| 2.6 | 球的位置随事件更新 | 播放模拟 | 小黑点随时间移动，不会卡住 |
| 2.7 | 进球事件触发比分变化 | 播放 + 观察 HUD | 每次 goal 事件比分 +1，HUD 同步 |
| 2.8 | 事件时间轴可 scrub | 拖拽进度条 | 能快进到第 80 分钟直接看 |
| 2.9 | 控制台无错误 | 浏览器 DevTools Console | 无红色 error |
| 2.10 | 倍速切换 | 点击 1x/5x/10x 按钮 | 动画速度正确变化 |

### 🔁 P2 单项修复 + 使用 `/verify`

```
/verify TEST.md P2 第 X 项的通过标准：[复制标准]。如果失败，定位 frontend/ 下问题代码并修复。
```

### 🔄 P2 批量修复（`/loop` + `/verify` 组合）

```
/loop 20m 用 /verify 依次验证 TEST.md P2 全部 10 个检查项。对每个失败项：读取 frontend/components/ 和 frontend/lib/simulation/ 相关代码，定位问题并修复。修复后重新用 /verify 验证该项。全部通过才停止。每 2 轮汇报当前通过情况。
```

---

# 🎥 P3 — 3D 基础场景验收

**目标**：Three.js 3D 球场、22 个通用球员模型、镜头、基础动画就位。

## P3 Checklist

| # | 检查项 | 执行命令 / 方式 | 通过标准 |
|---|--------|---------|---------|
| 3.1 | R3F 场景渲染 | `/verify` 截图 3D 场景 | 能看到 3D 绿色球场 + 草地纹理 + 看台/天空盒 |
| 3.2 | 22 个 3D 球员模型加载 | 视觉检查 + 性能面板 | 模型全部就位，两队球衣颜色不同 |
| 3.3 | 球员跑动动画 | 播放模拟 | 球员不是滑行，有跑动骨骼动画 |
| 3.4 | 球 3D 物理 | 视觉检查 | 传球有弧线，射门有高度，弹地合理 |
| 3.5 | 转播机位 | 默认视角 | 斜上方 30°，能看到全场 |
| 3.6 | 机位切换 | 按键 1/2/3 | 切换到全景 / 球员特写 / 进攻视角 |
| 3.7 | FPS 性能 | 浏览器性能面板 | 正常播放时 ≥ 30 FPS（目标 60） |
| 3.8 | 阵型可视化 | 模拟初始 | 荷兰 5-3-2、西班牙 4-3-3 的位置清晰 |
| 3.9 | 球员跟随球运动 | 持球跑动期间 | 距球近的球员会追球，远的回防 |
| 3.10 | 越位线检测 | 暂停后查看 | 防守线整齐，进攻球员不会穿越防线 |

### 🔄 P3 批量修复（`/loop` + `/verify`）

```
/loop 30m 用 /verify 依次验证 TEST.md P3 全部 10 项。失败项：读取 frontend/components/scene/ 相关组件（Field、Player、Ball、Camera）并修复。注意 3D 性能问题可能需要 LOD/InstancedMesh 优化。每轮汇报进度。
```

---

# 👤 P4 — 球员真人化验收

**目标**：球员能认出是谁——脸部贴图 + 名字牌 + 号码。

## P4 Checklist

| # | 检查项 | 通过标准 |
|---|--------|---------|
| 4.1 | 脸部贴图正确加载 | 切特写能看到球员真人脸（虽然只是 billboard 贴图） |
| 4.2 | 球衣号码显示 | 每个球员后背有号码，与 players 表一致 |
| 4.3 | 名字悬浮牌 | 鼠标悬停球员显示中文名 |
| 4.4 | 关键球员可识别 | 范佩西（9 号）、罗本（11 号）、哈维（8 号）、伊涅斯塔（6 号）、卡西利亚斯（1 号）均能认出 |
| 4.5 | 照片缺失降级 | 缺照片球员使用默认剪影 + 名字 |
| 4.6 | 加载性能 | 22 个贴图加载不阻塞首屏（渐进加载） |

### 🔄 P4 批量修复

```
/loop 20m 用 /verify 依次验证 TEST.md P4 全部 6 项。重点检查 frontend/components/scene/Player.tsx 的贴图逻辑和 backend 中 photo_url 的传递链路。
```

---

# ✨ P5 — AI 与精致化验收

**目标**：2014 荷兰 5-1 西班牙完整复刻，感观"真"。

## P5 Checklist

| # | 检查项 | 通过标准 |
|---|--------|---------|
| 5.1 | 决策树生效 | 罗本持球时更多突破射门，哈维持球时更多短传（符合 FIFA 属性） |
| 5.2 | 引力场"软导演" | 剧本中第 44 分钟范佩西进球时，球在 40-43 分钟会自然流向范佩西 |
| 5.3 | 进球前镜头切换 | 进球前 2s 自动切球员特写 |
| 5.4 | 进球慢放 0.5× | 进球瞬间画面减速，再恢复正常速度 |
| 5.5 | 庆祝动画 | 进球后球员播放庆祝动作（Mixamo） |
| 5.6 | 中文解说字幕 | 事件发生时弹出字幕，例如"第 44 分钟！范佩西飞身头球破门！荷兰 1-1 西班牙！" |
| 5.7 | 解说不重复 | 90 分钟内同类事件用不同模板/副词 |
| 5.8 | HUD 完整 | 比分、时间、控球率、射门数实时更新 |
| 5.9 | 特殊动作：飞身头球 | 范佩西第 44 分钟进球触发飞身鱼跃动画 |
| 5.10 | "再模拟一次" | 点击按钮得到不同的比赛过程（但结果分布稳定） |

### 🔄 P5 批量修复

```
/loop 45m 用 /verify 依次验证 TEST.md P5 全部 10 项。这是最复杂的阶段，修复 AI 决策树/引力场/解说/特殊动画问题。如果 /verify 某项反复失败超过 3 次，标记为 BLOCKED 跳过并继续，最后汇总 BLOCKED 项。
```

---

# 🏆 最终集成测试：2014 荷兰 5-1 西班牙复刻

**目标**：端到端完整演绎这场经典比赛。

## 最终验收 Checklist

| # | 检查项 | 通过标准 |
|---|--------|---------|
| F.1 | 从空数据库 → 完整比赛 | `rm db.sqlite && python scripts/seed_2014_wc.py && npm run dev` 后能看到完整比赛 |
| F.2 | 比分分布合理 | 跑 100 次模拟：5-1 概率 2-8%；荷兰胜率 ≥ 55% |
| F.3 | 范佩西 + 罗本进球占比 | 跑 100 次模拟，两人进球数占荷兰总进球 ≥ 55% |
| F.4 | 完整观赛体验（5-10 倍速） | 从开球到终场 9-18 分钟，画面流畅无卡顿 |
| F.5 | 关键瞬间感观 | 当出现 5-1 比分时，观感接近真实比赛（进球分布、场面强弱） |
| F.6 | 泛用性 | 切换到其它两队（如巴西 vs 德国）也能正常模拟，不报错 |
| F.7 | 浏览器兼容 | Chrome / Safari 最新版都能跑 |
| F.8 | 移动端降级 | 手机访问虽不如桌面流畅，但不崩溃（可仅显示 2D 模式） |

### 🔄 最终集成自动化

```
/loop 60m 执行 TEST.md 最终集成测试的 8 项。全部需要同时通过。失败策略：
1. 用 /verify 跑视觉类检查（F.4, F.5, F.6, F.7, F.8）
2. 用 pytest 跑数据类检查（F.2, F.3）
3. 用 bash 跑端到端（F.1）
任一项失败：修复 → 全量重跑 → 直到 8 项同时通过。
```

---

# 🎛️ 自动化测试编排

## 全量 CI 流程（单次）

```bash
# 1. 后端单元测试
cd backend && pytest tests/ -v

# 2. 前端单元测试
cd frontend && npm run test

# 3. API 集成测试
cd backend && pytest tests/integration/ -v

# 4. 视觉 E2E（Playwright）
cd frontend && npm run test:e2e

# 5. 数据契约校验
python scripts/validate_contract.py
```

## 完整自动修复编排（`/loop` 嵌套）

> **适用场景**：开发完一轮后，想让 Claude Code 挂机反复调教到全绿。

```
/loop 2h 依次执行 TEST.md 的 P0 → P1 → P2 → P3 → P4 → P5 → 最终集成。
- 每个阶段内部调用该阶段的 /loop 批量修复指令
- 前一阶段未 100% 通过时不进入下一阶段
- 每 30 分钟汇报一次进度（当前所在阶段 / 通过 N/M / BLOCKED 项）
- 全部通过后生成 `/Users/macbookpro/Desktop/claude_project/football/TEST_REPORT.md`（包含通过率、耗时、BLOCKED 项清单）后停止循环
```

## 单阶段 `/verify` 快捷命令

```
/verify P0  → 仅跑 P0 的 Checklist
/verify P1  → 仅跑 P1 的 Checklist
...
/verify all → 跑全部阶段
```

（注：实际 `/verify` skill 不直接支持这种参数语义，使用时需把 TEST.md 对应章节内容粘贴给它，或自己起一个包装 skill。）

---

# 🚧 BLOCKED 项处理规则

某个检查项反复失败 ≥ 3 次时：

1. 在该项后加 🚧 标记
2. 记录到本文档底部的 **BLOCKED 清单**
3. `/loop` 跳过该项，继续后续
4. 手动排查后清除标记

## BLOCKED 清单（待更新）

_（当前无 BLOCKED 项）_

---

# 📝 测试执行记录模板

建议每轮 `/loop` 在 `test_runs/` 下生成一个时间戳文件：

```
test_runs/2026-04-21T15-30-00.md
---
## 本轮结果

| 阶段 | 通过 | 失败 | BLOCKED |
|------|------|------|---------|
| P0   | 10/10 | 0 | 0 |
| P1   | 11/12 | 1 | 0 |
| ...  | ...  | ... | ... |

## 失败项详情
- P1.7: 罗本进球占比只有 18%，期望 ≥ 25%
  - 原因：xG_share 字段未正确归一化
  - 修复：app/predict/sampling.py 第 42 行
  - 已修复：✅

## BLOCKED 项
（无）
```

---

# 🔗 关联文档

- [DESIGN.md](./DESIGN.md) — 系统设计
- [README.md](./README.md) — 项目说明（待建）
- [backend/README.md](./backend/README.md) — 后端启动（待建）
- [frontend/README.md](./frontend/README.md) — 前端启动（待建）
