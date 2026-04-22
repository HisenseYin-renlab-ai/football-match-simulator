# 球员角色系统说明

## 模型来源

使用 **Quaternius Animated Men Pack**（CC0 公共领域授权，免费商用）
下载地址：https://poly.pizza/bundle/Animated-Men-Pack-DAC9SDgMQT

共 4 个 GLB 文件，放置于 `backend/static/players/`：

| 文件 | 原始文件名 |
|------|-----------|
| `man1.glb` | Man.glb |
| `man2.glb` | Man in Long Sleeves.glb |
| `man3.glb` | Man in Suit.glb |
| `man4.glb` | Man-fjHyMd5Wxw.glb |

每个模型内置 11 个动画片段：

```
HumanArmature|Man_Walk       — 走路（球员移动时播放）
HumanArmature|Man_Idle       — 待机（球员静止时播放）
HumanArmature|Man_Run        — 跑步（备用）
HumanArmature|Man_Clapping   — 鼓掌（进球庆祝时播放）
HumanArmature|Man_Jump       — 跳跃
HumanArmature|Man_Punch      — 出拳
HumanArmature|Man_Death      — 倒地
HumanArmature|Man_RunningJump
HumanArmature|Man_Sitting
HumanArmature|Man_Standing
HumanArmature|Man_SwordSlash
```

---

## 加载流程

```
simulate() 点击
    ↓
preloadAllPlayerModels()
    先加载 man1.glb（阻塞，保证快速启动）
    其余 man2/3/4.glb 后台并行加载（非阻塞）
    ↓
resetState(result)
    makeGLBPlayerMesh() × 22
    ↓
游戏开始
```

### 关键函数

**`preloadAllPlayerModels()`**
- 先 await 第一个模型，确保启动不卡顿
- 剩余3个用 `Promise.all` 后台加载，加载完自动填入 `PLAYER_PROTOS`

**`makeGLBPlayerMesh(kit, number, nameZh, playerData)`**
- 按 `playerData.id % 4` 选用哪个基础模型（22人轮流使用4种外形）
- 用 `SkeletonUtils.clone()` 克隆，保证每个球员有独立骨骼和动画状态
- 按球员 `physical` 属性缩放身高/体型（范围 0.88x ~ 1.08x）
- 材质染色：球衣颜色 60% 混合到非皮肤材质上
- 挂载 AnimationMixer，同时准备 Walk / Idle / Clapping 三个 Action

---

## 材质染色逻辑

皮肤材质识别：与内置7个肤色色标进行 RGB 欧氏距离比较，距离 < 0.35 认为是皮肤，不染色。

```js
const SKIN_TONES = [
  0xffe0bd, 0xf1c27d, 0xe0ac69,  // 浅色
  0xc68642, 0x8d5524, 0x7a4019, 0x5c2e00  // 深色
];

function colorDist(a, b) {
  return Math.sqrt((a.r-b.r)**2 + (a.g-b.g)**2 + (a.b-b.b)**2);
}

// 非皮肤材质：原色 40% + 球衣色 60%
mm.color.lerp(shirtCol, 0.6);
```

---

## 动画状态切换

| 状态 | 动画 |
|------|------|
| 球员静止 | `Man_Idle`（权重渐变至1） |
| 球员移动 | `Man_Walk`（权重渐变至1，timeScale 按速度缩放） |
| 进球庆祝 | `Man_Clapping`（持续 `celebrating` 倒计时秒数） |

Walk/Idle 通过 `setEffectiveWeight` 平滑交叉淡入淡出（过渡系数 `dt × 8`）。

---

## 后端静态文件服务

`backend/app/main.py` 通过 FastAPI `StaticFiles` 挂载：

```python
app.mount("/static", StaticFiles(directory="static"), name="static")
```

模型访问地址：`http://127.0.0.1:8765/static/players/man1.glb`

---

## 未来升级路径

1. **Ready Player Me**（如网络可访问）：通过 API 批量生成22个不同脸型/肤色的写实头像，替换基础模型，代码已预留 `swapToRPMAvatar()` 接口
2. **Mixamo 动画扩展**：下载射门、铲球、犯规动画，在对应事件触发时播放
3. **球衣号码贴图**：在染色基础上用 Canvas 绘制号码纹理，叠加到胸部 mesh
