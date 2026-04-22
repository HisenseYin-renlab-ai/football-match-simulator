# 足球比赛预测与 3D 模拟系统 — 设计文档

> **一句话定义**：基于真实数据的通用足球比赛预测引擎 + 浏览器端 3D 实时赛场呈现。用户选两支球队，系统调用预测引擎输出 90 分钟剧本，前端用 Three.js 以转播级画面演出整场比赛。

---

## 📌 基本信息

| 项 | 值 |
|----|----|
| 项目名 | Football Match Simulator（暂定） |
| 工作目录 | `/Users/macbookpro/Desktop/claude_project/football` |
| 首个测试用例 | **2014 世界杯小组赛 荷兰 5-1 西班牙**（2014-06-13） |
| 解说语言 | 中文 |
| 模拟速度 | 默认 5-10 倍速，关键事件自动减速至 0.5 倍 |
| 干预方式 | 无人工干预，完全由数据驱动 |

---

## 🎯 核心设计决策（已拍板）

| 决策点 | 选择 | 说明 |
|--------|------|------|
| 球员 3D 形象 | **通用人形 + 脸部贴图** | 统一身体模型，球员照片作为头部 billboard 贴图 |
| 球员属性数据源 | **FIFA 游戏评分** | 爬 SoFIFA 的 6 属性体系（速度/射门/传球/盘带/防守/体能） |
| 模拟哲学 | **混合方案**（事件驱动 + 实时模拟） | 预测引擎生成剧本 → 前端自由模拟 → 临近关键事件时引力场微调 |
| 项目范围 | **国家队**（32-50 支）优先 | 俱乐部延后 |
| 用户交互 | **选两队后纯观看**（无中途干预） | 阵型/首发/战术由爬取的教练数据自动决定 |

---

## 🏗️ 整体架构

```
┌──────────────────────────────────────────────────────┐
│ [3] 前端：Next.js + React Three Fiber                 │
│    - 球队选择器                                        │
│    - 3D 球场（转播级视角 + 特写 + 回放）              │
│    - 解说字幕与比分 HUD                                │
│    - 事件时间轴进度条                                  │
└──────────────────┬───────────────────────────────────┘
                   │ REST (预测) + WebSocket (实时事件)
┌──────────────────┴───────────────────────────────────┐
│ [2] 预测服务：Python + FastAPI                        │
│    - Dixon-Coles 比分模型                             │
│    - 事件时间轴生成器                                  │
│    - 战术/首发/换人推断                                │
│    POST /predict  {teamA_id, teamB_id, context}       │
│         → {score, timeline[], lineups, tactics}       │
└──────────────────┬───────────────────────────────────┘
                   │
┌──────────────────┴───────────────────────────────────┐
│ [1] 数据层：SQLite + 爬虫                             │
│    - 球员 / 球队 / 教练 / 历史对战 / Elo / 照片        │
│    - 爬虫：Playwright + Python                        │
│    - 数据源：FBref / eloratings / SoFIFA / 维基百科   │
└──────────────────────────────────────────────────────┘
```

---

## 🛠️ 技术栈

| 层 | 选型 | 理由 |
|----|------|------|
| 预测服务 | Python 3.11 + FastAPI | `penaltyblog` 有现成 Dixon-Coles；Pandas/Numpy 生态 |
| 爬虫 | Playwright (Python) | 处理反爬、动态页面 |
| 数据库 | SQLite（MVP）→ PostgreSQL（可选升级） | 零配置启动 |
| 前端框架 | Next.js 14 (App Router) | SSR + 路由开箱即用 |
| 3D 引擎 | Three.js via **React Three Fiber** + **drei** | 组件化管理 22 个球员比裸 Three.js 省 10 倍代码 |
| 球物理 | 自研简化模型（非 Rapier） | 23 刚体+碰撞在浏览器性能吃紧 |
| 角色动画 | **Mixamo** 免费 glTF（跑/踢/庆祝） | 不用自己做动捕 |
| 通信 | REST（预测请求）+ WebSocket（事件流推送） | 比赛进行时实时同步 |
| 部署 | 前端 Vercel / 后端 Fly.io 或本地 | 均支持免费层 |

---

## ⚽ 模拟机制（六层）

### Layer 1 — 整场比分概率分布（Dixon-Coles）

```
λ_home = exp(α_A - β_B + γ_home)
λ_away = exp(α_B - β_A)
```

其中 α=进攻评分、β=防守评分、γ=主场优势。

```python
P(A=x, B=y) = Poisson(x; λ_A) × Poisson(y; λ_B) × τ(x, y, λ_A, λ_B, ρ)
```

ρ 为 Dixon-Coles 修正项，拉高低比分概率。从概率分布中**采样**一个比分。

### Layer 2 — 进球时间采样

基于历史数据的 15 分钟桶分布（非均匀）：
- 0-15': ~11%
- 16-30': ~13%
- 31-45': ~15%
- 46-60': ~14%
- 61-75': ~17%
- 76-90': ~30%

从这个分布按比分条数采样进球时间。

### Layer 3 — 进球者/助攻者/方式采样

- **进球者**：按球员的 xG_share 权重采样
- **助攻者**：按队友 assist_share 权重采样
- **方式**：头球/劲射/任意球/点球，按该球员的历史进球类型分布采样

### Layer 4 — 非进球事件时间轴

- 射门数（泊松分布，μ = 场均射门）
- 角球（泊松分布）
- 黄/红牌（按球员 aggression 评分）
- 换人（按教练历史换人时间分布，通常 60-75 分钟集中）
- 控球率分段

全部事件按时间戳排序，形成完整剧本 JSON：

```json
[
  {"t": 240, "type": "goal", "team": "NED", "scorer": "Van Persie", "assist": "Blind", "method": "header"},
  {"t": 1680, "type": "goal", "team": "NED", "scorer": "Robben", ...},
  {"t": 3300, "type": "substitution", "out": "Silva", "in": "Pedro"},
  ...
]
```

### Layer 5 — 22 球员实时行为模拟

**5a. 状态机**（每球员每帧）：
`IDLE → CHASE_BALL → WITH_BALL → {DRIBBLE, PASS, SHOOT}`

**5b. 群体行为**（Steering Behaviors）：
```python
velocity = (
    seek_force(target_pos) * 1.0 +
    formation_force(base_pos) * 0.8 +
    separation_force(teammates) * 0.5 +
    pursue_force(ball) * role_weight +
    offside_trap_force() * 0.3
) * player.speed_rating / 100
```

**5c. 阵型动态平移**：
```python
formation_center_x = ball.x * 0.3 + team_base_x * 0.7
```
球在对方半场全队前压，己方半场整体回撤。

**5d. 持球者决策树**：
```python
options = []
if distance_to_goal < 30:
    options.append(("shoot", shooting_skill × (1 - pressure) × xG_at_pos))
for teammate in open_teammates:
    options.append(("pass", passing_skill × line_clearness × teammate_danger))
options.append(("dribble", dribbling_skill × space_ahead))
return max(options)
```

球员 FIFA 属性自然决定风格：罗本 (shooting=86, dribbling=92) 偏向突破射门；哈维 (passing=93) 偏向传球。

**5e. 球物理（简化模型）**：
```python
ball.velocity *= 0.98          # 空气阻力
ball.velocity.z -= 9.8 * dt    # 重力
if ball.z <= 0:
    ball.velocity.z *= -0.5    # 弹地
    ball.velocity.xy *= 0.7    # 摩擦
```

### Layer 6 — 剧本和即兴的对齐（混合方案核心）

临近剧本事件时，通过"引力场"参数微调让关键事件自然发生：

```python
if time_to_scripted_goal < 60s:
    ball_attraction_to[scorer] *= 1.5
    team_attack_pressure *= 1.3
    opponent_defense_reaction *= 0.9

if scripted_time_reached and event_not_triggered:
    force_trigger_event()  # 兜底脚本
```

效果：前 85 分钟完全自由模拟，关键时刻被温和"导演"，观众不感知。

### Layer 7 — 镜头与中文解说

- **默认机位**：转播级斜上方 30°，追球
- **自动切换**：进球前 2s 切特写 → 进球瞬间慢放 0.5× → 庆祝机位 → 回放
- **解说模板**（示例）：
  ```
  "第{t}分钟！{scorer}的{method}破门！{team}{score}！"
  "漂亮的传球！{passer}找到了前插的{receiver}！"
  "{player}的射门偏出！太可惜了！"
  ```
  100 条模板 + 随机副词覆盖 90 分钟无重复。

---

## 🔄 数据流

```
[爬虫一次性]
 FBref + SoFIFA + eloratings + 维基百科
          ↓
 SQLite: teams / players / matches / coaches / photos
          ↓
[用户选 NED vs ESP，触发请求]
          ↓
 POST /predict
          ↓
 Dixon-Coles 算比分分布 → 采样得 "5-1"
          ↓
 采样进球时间 + 进球者 + 非进球事件
          ↓
 返回完整 90 分钟事件 JSON（剧本）
          ↓
[前端加载 22 个球员模型 + 脸部贴图]
          ↓
[每帧 60fps：状态机 + 群体行为 + 决策 + 球物理]
          ↓
[临近剧本事件时引力场调整]
          ↓
[事件触发：切镜头 + 弹字幕 + 播解说]
          ↓
  🎮 用户看到的 3D 直播
```

---

## 🗄️ 数据库 Schema（v1）

```sql
-- 球队
CREATE TABLE teams (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  country_code TEXT,        -- ISO 3166（国家队）或俱乐部代码
  type TEXT,                -- 'national' | 'club'
  primary_color TEXT,       -- 球衣主色
  secondary_color TEXT,
  logo_url TEXT,
  elo_rating REAL,
  updated_at TIMESTAMP
);

-- 球员
CREATE TABLE players (
  id INTEGER PRIMARY KEY,
  full_name TEXT NOT NULL,
  team_id INTEGER REFERENCES teams(id),
  position TEXT,            -- GK/DF/MF/FW 细分
  jersey_number INTEGER,
  height_cm INTEGER,
  photo_url TEXT,
  -- FIFA 属性
  overall INTEGER,
  pace INTEGER, shooting INTEGER, passing INTEGER,
  dribbling INTEGER, defending INTEGER, physical INTEGER,
  -- 衍生
  xg_share REAL, assist_share REAL, aggression REAL,
  updated_at TIMESTAMP
);

-- 教练
CREATE TABLE coaches (
  id INTEGER PRIMARY KEY,
  name TEXT,
  team_id INTEGER REFERENCES teams(id),
  preferred_formation TEXT,     -- e.g. '4-3-3'
  avg_sub_minutes TEXT,         -- JSON array [60, 70, 80]
  style_tags TEXT               -- JSON ['possession', 'high-press']
);

-- 历史比赛
CREATE TABLE matches (
  id INTEGER PRIMARY KEY,
  date DATE,
  home_team_id INTEGER, away_team_id INTEGER,
  home_score INTEGER, away_score INTEGER,
  competition TEXT,              -- 'World Cup 2014', 'Euro 2020' ...
  events_json TEXT               -- 用于拟合和作为历史 ground truth
);
```

---

## 🔌 API 契约（v1）

### `POST /predict`

**请求**：
```json
{
  "home_team_id": 42,
  "away_team_id": 17,
  "context": {
    "competition": "World Cup 2014",
    "venue": "Salvador",
    "date": "2014-06-13"
  }
}
```

**响应**：
```json
{
  "final_score": {"home": 1, "away": 5},
  "probability": 0.043,
  "lineups": {
    "home": {"formation": "4-3-3", "starters": [...], "bench": [...]},
    "away": {"formation": "5-3-2", "starters": [...], "bench": [...]}
  },
  "timeline": [
    {"t": 1620, "type": "goal", "team": "home", "scorer_id": 9, "assist_id": 14, "method": "penalty"},
    {"t": 2640, "type": "goal", "team": "away", "scorer_id": 23, "method": "header"},
    ...
  ],
  "meta": {
    "home_xG": 1.2,
    "away_xG": 3.4,
    "possession": [52, 48]
  }
}
```

---

## 🚀 分阶段开发路线

| 阶段 | 周期 | 交付物 | 完成标准 |
|------|------|--------|---------|
| **P0 数据地基** | 3-5 天 | 爬虫 + SQLite + 2014 WC 数据（西班牙、荷兰 + 其他核心队） | 两队 23 人花名册 + FIFA 属性 + 照片齐全 |
| **P1 预测引擎** | 3-5 天 | FastAPI `/predict` 返回完整 JSON | `curl` 测试荷兰 vs 西班牙能得到事件时间轴 |
| **P2 2D 原型** | 2-3 天 | Canvas 俯视图播放事件流 | 事件流播放顺畅，验证数据契约 |
| **P3 3D 基础场景** | 5-7 天 | R3F 球场 + 通用球员模型 + 基础动画 + 转播机位 | 22 人能在场上自由跑位 |
| **P4 球员真人化** | 3-5 天 | 脸部贴图 + 名字牌 + 号码 | 能认出 C 罗、罗本、范佩西 |
| **P5 AI 与精致化** | 1-2 周 | 决策树、引力场、解说、慢放回放、转播级 UI | 2014 荷兰 5-1 西班牙完整复刻，感观"真" |

**总计**：~4-6 周（业余时间）。

---

## 🎯 P0 首个测试用例配置

### 比赛：2014 世界杯小组赛 荷兰 5-1 西班牙

| 项 | 数据 |
|----|------|
| 日期 | 2014-06-13 |
| 地点 | 巴西 萨尔瓦多，福塔内瓦新球场 |
| 实际比分 | 荷兰 5-1 西班牙 |
| 进球详情 | 27' 阿隆索(点球, ESP) / 44' 范佩西(头球, NED) / 53' 罗本(NED) / 64' 德弗里(NED) / 72' 范佩西(NED) / 80' 罗本(NED) |
| 阵型 | 西班牙 4-3-3 / 荷兰 5-3-2 |
| 关键球员 | 哈维、伊涅斯塔、科斯塔、卡西利亚斯 vs 范佩西、罗本、斯内德 |

### 验收标准
1. 预测引擎至少有 **3-5%** 概率输出 5-1 这样的大比分（历史罕见但可能）
2. 事件时间轴中**范佩西和罗本的进球权重显著高于其他人**（符合 FIFA 评分）
3. 3D 场景能识别出范佩西的**飞身鱼跃头球**（特殊动画触发）
4. 中文解说能正确播报球员姓名和事件

---

## ⚠️ 已知风险与应对

| 风险 | 应对 |
|------|------|
| SoFIFA 反爬 | 低频请求 + Playwright + 代理池，首次全量抓取后本地缓存 |
| 照片版权 | 只用维基百科（CC 协议）和球队官网公开图，避开 Getty |
| 3D 性能瓶颈 | LOD、InstancedMesh、动画裁剪 |
| 剧本与涌现冲突 | 引力场"软导演" + 90 分钟末尾的脚本兜底 |
| 历史数据稀疏（老比赛） | Dixon-Coles 用更宽的时间窗口拟合 |
| Dixon-Coles 低概率比分抽样 | 允许用户点"重新模拟"得到不同结果，保持观感新鲜 |

---

## 📁 推荐目录结构

```
football/
├── DESIGN.md                    # 本文档
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口
│   │   ├── predict/             # Dixon-Coles + 事件生成器
│   │   ├── data/                # ORM 模型
│   │   └── scrapers/            # 爬虫
│   ├── db.sqlite
│   ├── pyproject.toml
│   └── README.md
├── frontend/
│   ├── app/                     # Next.js App Router
│   ├── components/
│   │   ├── scene/               # R3F 球场、球员、球
│   │   ├── hud/                 # 比分板、解说字幕
│   │   └── selector/            # 球队选择
│   ├── lib/
│   │   ├── simulation/          # 状态机、群体行为、决策树
│   │   └── api.ts               # 调用后端
│   ├── public/
│   │   └── models/              # 通用 glTF 人形 + Mixamo 动画
│   ├── package.json
│   └── README.md
└── scripts/
    └── seed_2014_wc.py          # 初始化 2014 WC 数据脚本
```

---

## 🗺️ 下一步

**立即可做**：
1. 初始化 `backend/` 和 `frontend/` 项目骨架
2. 编写 P0 爬虫脚本，抓取荷兰、西班牙 2014 阵容 + FIFA 14 属性
3. 实现 `/predict` 最小版本（只跑 Dixon-Coles，不管事件）
4. 用 2D 原型验证事件流

**需要后续讨论**：
1. 是否要支持用户账号和比赛历史保存
2. 是否提供多语言切换（目前先中文）
3. 移动端适配策略
