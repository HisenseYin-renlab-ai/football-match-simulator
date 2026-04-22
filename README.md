# Football Match Simulator

基于 Dixon-Coles 概率模型 + 实时事件驱动的足球比赛预测与 2D 模拟系统。

> 配套文档：[DESIGN.md](./DESIGN.md) · [TEST.md](./TEST.md)

## 当前已实现（P0 + P1 + P2）

- ✅ **P0 数据层**：SQLite schema + 2014 WC 荷兰/西班牙花名册（46 名球员 + FIFA 属性 + 中文名 + 教练）
- ✅ **P1 预测引擎**：Dixon-Coles 比分分布 + 事件时间轴生成（进球/射门/角球/黄牌/换人）+ FastAPI
- ✅ **P2 2D 前端**：Canvas 俯视图 + 22 球员跑位 + 球追随 + 中文解说 + 倍速 + 时间轴拖动

## 未来工作（P3-P5）

- ⏳ P3 3D 场景（React Three Fiber）
- ⏳ P4 球员真人化（脸部贴图）
- ⏳ P5 决策树 AI + 引力场软导演 + 镜头切换

## 快速启动

### 依赖

- Python 3.10+
- 现代浏览器（Chrome/Safari 最新版）

### 启动

```bash
# 1. 后端
cd backend
pip install -r requirements.txt
python3 scripts/seed_db.py                # 一次性注入 2014 WC 数据
python3 -m uvicorn app.main:app --port 8765

# 2. 前端（新开一个终端）
cd frontend
python3 -m http.server 5500
# 打开浏览器访问 http://127.0.0.1:5500/index.html
```

### 使用

1. 首页选择两支球队（默认荷兰 vs 西班牙）
2. 点击"开始模拟"，后端生成 90 分钟剧本
3. 2D 球场开始播放：
   - ⏸/▶ 暂停播放
   - 倍速切换 1x / 5x / 10x / 20x
   - 拖动进度条快进/倒退
   - 右侧"实况解说"中文字幕
4. "再模拟一次"得到不同的比赛结果（保持概率分布一致）

## 目录结构

```
football/
├── DESIGN.md
├── TEST.md
├── README.md                     ← 本文件
├── backend/
│   ├── app/
│   │   ├── main.py               FastAPI 入口
│   │   ├── db.py                 SQLite 连接
│   │   ├── schema.sql            DDL
│   │   ├── data/seed_2014.py     2014 WC 荷兰/西班牙数据
│   │   └── predict/
│   │       ├── dixon_coles.py    比分分布
│   │       ├── lineups.py        阵型/首发/换人时间
│   │       ├── events.py         事件时间轴生成器
│   │       └── service.py        顶层服务
│   ├── scripts/seed_db.py
│   └── requirements.txt
└── frontend/
    └── index.html                单页应用（Canvas 2D + 中文解说）
```

## API 速查

### `GET /teams`
返回所有球队列表。

### `GET /teams/{id}/players`
返回指定球队花名册。

### `POST /predict`

请求：
```json
{ "home_team_id": 1, "away_team_id": 2, "seed": 42 }
```

响应：
```json
{
  "final_score": { "home": 3, "away": 1 },
  "probability": 0.07,
  "win_probabilities": { "home": 0.48, "draw": 0.25, "away": 0.27 },
  "lineups": { "home": { "formation": "5-3-2", "starters": [...], "bench": [...] }, ... },
  "timeline": [
    { "t": 0, "type": "kickoff", "team": "home" },
    { "t": 420, "type": "goal", "team": "home", "scorer_name": "罗宾·范佩西", ... },
    ...
  ],
  "meta": { "home_xG": 1.2, "away_xG": 1.4 }
}
```

## 预测质量自检（与 TEST.md 对齐）

在 `backend/` 下运行：

```bash
python3 -c "
from app.predict.service import predict_match
from collections import Counter
scores = Counter()
for i in range(500):
    r = predict_match(1, 2, seed=i)
    s = r['final_score']
    scores[(s['home'], s['away'])] += 1
for (h,a), n in scores.most_common(5):
    print(f'{h}-{a}: {n/5:.1f}%')
"
```

预期：最高频比分为 1-1 或 2-1，荷兰胜率 ~51%，范佩西+罗本 ≥55% NED 进球。

## 排错

- **前端 "无法连接到后端"**：确认后端监听在 8765 端口，`curl http://127.0.0.1:8765/health` 应返回 `{"status":"ok"}`
- **端口被占用**：改 `--port 9000` 后同步修改 `frontend/index.html` 顶部 `API_BASE`
- **DB 字段缺失**：`rm backend/db.sqlite && python3 scripts/seed_db.py` 重建

## 已知偏差（vs DESIGN.md）

| 设计 | 当前实现 | 原因 |
|------|---------|------|
| Next.js + React Three Fiber | 单文件 HTML + Canvas 2D | 省掉 npm 安装，P2 验证数据契约足矣；P3 再升级到 3D |
| Playwright 爬虫 | 硬编码 seed 数据 | SoFIFA 反爬复杂，先用准确的 FIFA 14 数值跑通端到端 |
| PostgreSQL | SQLite | MVP 零配置 |
