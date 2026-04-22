# Football Match Simulator

基于 Dixon-Coles 概率模型驱动的 **3D 足球比赛模拟器**，在浏览器中实时渲染 22 名球员的跑位、动画和事件解说。

---

## 效果预览

- 22 名 3D 球员角色（GLB 格式，含走路/待机/庆祝动画）
- 按场上位置分配不同体型（守门员高大、前锋灵活）
- 进球后球衣颜色染色 + 鼓掌庆祝动画
- 中文实况解说 + 倍速控制 + 时间轴拖动
- Dixon-Coles 概率模型：每次模拟结果不同，但长期分布吻合历史数据

---

## 技术栈

| 层 | 技术 |
|----|------|
| 预测引擎 | Dixon-Coles 比分分布模型（Python） |
| 后端 API | FastAPI + SQLite |
| 3D 渲染 | Three.js（CDN，无需 npm） |
| 角色模型 | Quaternius Animated Men Pack（CC0）/ Mixamo（升级用） |
| 数据 | 2014 世界杯 荷兰/西班牙 FIFA 属性 + 中文名 |

---

## 快速启动

**依赖：** Python 3.10+、现代浏览器（Chrome/Safari）

```bash
# 1. 安装后端依赖并注入数据（首次运行）
cd backend
pip install -r requirements.txt
python3 scripts/seed_db.py

# 2. 启动后端
python3 -m uvicorn app.main:app --port 8765

# 3. 启动前端（新开终端）
cd frontend
python3 -m http.server 5500
# 浏览器访问 http://127.0.0.1:5500/index.html
```

---

## 使用说明

1. 首页选择主客队（默认荷兰 vs 西班牙）
2. 点击 **"开始模拟"**，后端生成完整 90 分钟事件剧本
3. 3D 球场自动播放：
   - 拖动进度条快进 / 倒退
   - 倍速切换 1x / 5x / 10x / 20x
   - 鼠标拖拽旋转镜头，滚轮缩放
4. 点击 **"再模拟一次"** 得到不同比赛结果

---

## 目录结构

```
football/
├── frontend/
│   └── index.html                  单页应用（Three.js 3D）
├── backend/
│   ├── app/
│   │   ├── main.py                 FastAPI 入口
│   │   ├── db.py                   SQLite 连接
│   │   ├── schema.sql              数据库 DDL
│   │   ├── data/seed_2014.py       2014 WC 数据
│   │   └── predict/
│   │       ├── dixon_coles.py      比分概率分布
│   │       ├── lineups.py          阵型 / 首发 / 换人
│   │       ├── events.py           事件时间轴生成
│   │       └── service.py          顶层服务
│   ├── static/players/             GLB 球员模型（man1~4.glb）
│   ├── scripts/
│   │   ├── seed_db.py              数据注入脚本
│   │   └── mixamo_to_glb.py        Mixamo FBX → GLB 批量转换脚本
│   └── requirements.txt
├── Character.md                    球员模型系统说明
├── DESIGN.md                       产品设计文档
└── TEST.md                         测试标准
```

---

## 升级角色模型（Mixamo 方案）

当前使用 4 个通用男性 GLB 模型（Quaternius CC0）。如需替换为 8 个足球专用体型：

1. 登录 [mixamo.com](https://www.mixamo.com)（Adobe 账号免费）
2. 按 `backend/scripts/downloads/MIXAMO下载清单.md` 下载 8 个角色 + 5 个动画
3. 放入对应目录后运行：

```bash
/Applications/Blender.app/Contents/MacOS/Blender --background \
  --python backend/scripts/mixamo_to_glb.py
```

脚本自动合并动画、导出 `player1~8.glb` 并复制到 `backend/static/players/`。前端代码已就绪，会自动优先使用新模型，找不到时回退到原 man1~4.glb。

---

## API 文档

### `GET /teams`
返回所有球队列表。

### `POST /predict`

```json
// 请求
{ "home_team_id": 1, "away_team_id": 2, "seed": 42 }

// 响应
{
  "final_score": { "home": 3, "away": 1 },
  "win_probabilities": { "home": 0.48, "draw": 0.25, "away": 0.27 },
  "lineups": {
    "home": { "formation": "5-3-2", "starters": [...] }
  },
  "timeline": [
    { "t": 420, "type": "goal", "team": "home", "scorer_name": "罗宾·范佩西" }
  ],
  "meta": { "home_xG": 1.2, "away_xG": 1.4 }
}
```

---

## 排错

| 问题 | 解决方法 |
|------|---------|
| 前端"无法连接后端" | 确认后端运行在 8765 端口：`curl http://127.0.0.1:8765/health` |
| 端口冲突 | `--port 9000` 启动后同步修改 `index.html` 顶部 `API_BASE` |
| 数据库字段缺失 | `rm backend/db.sqlite && python3 scripts/seed_db.py` 重建 |
| GLB 模型加载失败 | 确认后端已启动（模型通过 FastAPI StaticFiles 服务） |
