# 项目快照 · Football Match Simulator

> 最后更新：2026-04-22  
> 用途：清除上下文后读此文件即可完整恢复工作现场

---

## 一、项目是什么

3D 足球比赛模拟器。选两支球队 → 后端用 Dixon-Coles 模型生成 90 分钟事件剧本 → 前端 Three.js 渲染 22 名 3D 球员实时跑位 + 动画 + 中文解说。

**GitHub：** https://github.com/Hisensen/football-match-simulator  
**本地路径：** `/Users/macbookpro/Desktop/claude_project/football/`

---

## 二、当前技术栈

| 层 | 实现 |
|----|------|
| 后端 | FastAPI + SQLite，监听 `127.0.0.1:8765` |
| 预测引擎 | Dixon-Coles 比分分布，`backend/app/predict/` |
| 数据 | 2014 WC 荷兰/西班牙，46名球员，FIFA属性+中文名 |
| 3D渲染 | Three.js（CDN引入，单文件HTML，无npm） |
| 球员模型 | 4个 Quaternius CC0 GLB（man1~4.glb），含11个动画片段 |
| 前端入口 | `frontend/index.html`（1500行，单页应用） |

---

## 三、目录结构

```
football/
├── frontend/index.html                 ← 全部前端代码（Three.js 3D）
├── backend/
│   ├── app/
│   │   ├── main.py                     FastAPI 入口 + StaticFiles挂载
│   │   ├── db.py                       SQLite连接
│   │   ├── schema.sql                  DDL
│   │   ├── data/seed_2014.py           2014WC数据
│   │   └── predict/
│   │       ├── dixon_coles.py          比分概率分布
│   │       ├── lineups.py              阵型/首发/换人
│   │       ├── events.py               事件时间轴
│   │       └── service.py              顶层服务（调用入口）
│   ├── static/players/
│   │   ├── man1.glb ~ man4.glb         现役球员模型（Quaternius CC0）
│   │   └── player1.glb ~ player8.glb   ← 待生成（Mixamo升级后放这里）
│   ├── scripts/
│   │   ├── seed_db.py                  注入数据库
│   │   ├── mixamo_to_glb.py            ← 关键脚本：Mixamo FBX→GLB批量转换
│   │   └── downloads/
│   │       ├── MIXAMO下载清单.md        详细下载步骤
│   │       ├── characters/             ← 放8个角色FBX（待下载）
│   │       └── animations/             ← 放5个动画FBX（待下载）
│   └── requirements.txt
├── Character.md                        球员模型系统文档
├── DESIGN.md                           产品设计文档
├── PROJECT_STATE.md                    ← 本文件
└── README.md                           GitHub展示用README
```

---

## 四、前端关键代码位置（index.html）

| 功能 | 大约行号 | 说明 |
|------|---------|------|
| 模型URL配置 | ~472 | `PLAYER_MODEL_URLS`（player1~8）+ `FALLBACK_URLS`（man1~4） |
| 位置→体型映射 | ~486 | `POSITION_MODEL_MAP`，守门员用高大型，前锋用灵活型 |
| 预加载模型 | ~499 | `preloadAllPlayerModels()`，先加载第一个再后台并行其余 |
| 创建球员 | ~525 | `makeGLBPlayerMesh(kit, number, nameZh, playerData, role)` |
| 动画查找 | ~550 | 同时兼容 `HumanArmature|Man_Walk` 和 `Man_Walk` 两种命名 |
| 动画状态切换 | ~900左右 | Walk/Idle权重渐变，celebAction进球庆祝 |
| 皮肤识别 | ~500 | `isSkinLike()`，7个肤色色标做欧氏距离判断，防止染色球衣时染到皮肤 |

---

## 五、GLB 动画片段命名约定

前端代码同时兼容两套命名（新旧模型平滑过渡）：

| 用途 | Quaternius原名 | Mixamo导出后重命名为 |
|------|--------------|-------------------|
| 走路 | `HumanArmature\|Man_Walk` | `HumanArmature\|Man_Walk` |
| 待机 | `HumanArmature\|Man_Idle` | `HumanArmature\|Man_Idle` |
| 庆祝 | `HumanArmature\|Man_Clapping` | `HumanArmature\|Man_Clapping` |
| 踢球 | ❌ 无 | `HumanArmature\|Man_Kick`（新增） |

---

## 六、当前未完成的事：Mixamo 升级

### 目标
把现在的4个通用男性模型换成8个足球专用体型（守门员/后卫/中场/前锋各有不同身材）。

### 状态
- ✅ 前端代码已改好（支持8个player*.glb，自动回退到man*.glb）
- ✅ Blender转换脚本已写好（`backend/scripts/mixamo_to_glb.py`）
- ✅ 下载清单已写好（`backend/scripts/downloads/MIXAMO下载清单.md`）
- ❌ **还没下载 Mixamo 文件**（需要手动操作）

### 下一步操作
1. 去 https://www.mixamo.com 用 Adobe 账号登录
2. 按 `backend/scripts/downloads/MIXAMO下载清单.md` 下载：
   - **8个角色 FBX**（带皮肤）→ 放入 `downloads/characters/`
   - **5个动画 FBX**（无皮肤）→ 放入 `downloads/animations/`
3. 确认 Blender 已安装，运行：
   ```bash
   /Applications/Blender.app/Contents/MacOS/Blender --background \
     --python backend/scripts/mixamo_to_glb.py
   ```
4. 脚本自动输出 player1~8.glb 并复制到 `backend/static/players/`

### 需要下载的8个 Mixamo 角色
| 序号 | 角色名 | 体型 | 用于位置 |
|------|--------|------|---------|
| 1 | Remy | 标准运动员 | 中场 |
| 2 | James | 高挑偏瘦 | 中后卫 |
| 3 | Ty | 矮壮结实 | 中后卫 |
| 4 | Mutant | 宽肩肌肉 | 守门员 |
| 5 | Bryce | 青年纤细 | 前锋 |
| 6 | Mremireh O'Derrre | 中等偏矮 | 边后卫 |
| 7 | Yaku | 亚洲体型 | 中场 |
| 8 | Prisoner | 粗壮重量级 | 后腰 |

### 需要下载的5个动画
| 文件名 | Mixamo搜索词 |
|--------|------------|
| Walking.fbx | Walking |
| Running.fbx | Running |
| Idle.fbx | Breathing Idle |
| SoccerKick.fbx | Soccer Kick |
| Celebrating.fbx | Cheering 或 Victory Idle |

---

## 七、如何本地运行

```bash
# 终端1：后端
cd /Users/macbookpro/Desktop/claude_project/football/backend
pip install -r requirements.txt        # 首次
python3 scripts/seed_db.py             # 首次
python3 -m uvicorn app.main:app --port 8765

# 终端2：前端
cd /Users/macbookpro/Desktop/claude_project/football/frontend
python3 -m http.server 5500
# 浏览器访问 http://127.0.0.1:5500/index.html
```

---

## 八、GitHub 推送方式

```bash
# 已配置好 gh CLI + SSH，直接：
git add .
git commit -m "描述"
git push
```

git 用户信息（`~/.gitconfig`）：name = Hisense，配的是 Gitee 邮箱，但 GitHub 推送走 gh 的凭证，账号是 `Hisensen`。

---

## 九、已知问题和偏差

| 问题 | 现状 |
|------|------|
| 球员模型体型差异小 | man1~4体型相近，等Mixamo模型替换后解决 |
| 射门动画未触发 | `kickAction` 已挂载，但事件系统暂未调用，待后续接入 |
| 数据只有2014WC两支队 | 荷兰(id=1) / 西班牙(id=2)，扩充需往seed_2014.py加数据 |
| SQLite无法并发 | MVP够用，多用户场景需换PostgreSQL |
