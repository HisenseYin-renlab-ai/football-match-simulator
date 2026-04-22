# Mixamo 下载清单

网址：https://www.mixamo.com  
登录：Adobe 账号（免费）

---

## 第一部分：下载 8 个角色（放入 characters/ 文件夹）

在 Mixamo 顶部切换到 **Characters** 标签，搜索以下角色名：

| 序号 | 搜索词 | 体型特征 | 文件重命名为 |
|------|--------|----------|------------|
| 1 | `Remy` | 标准运动员 | `01_Remy.fbx` |
| 2 | `James` | 高挑偏瘦 | `02_James.fbx` |
| 3 | `Ty` | 矮壮结实 | `03_Ty.fbx` |
| 4 | `Mutant` | 宽肩肌肉 | `04_Mutant.fbx` |
| 5 | `Bryce` | 青年纤细 | `05_Bryce.fbx` |
| 6 | `Mremireh O'Derrre` | 中等偏矮 | `06_Mremireh.fbx` |
| 7 | `Yaku` | 亚洲体型 | `07_Yaku.fbx` |
| 8 | `Prisoner` | 粗壮重量级 | `08_Prisoner.fbx` |

### 每个角色的下载设置：

1. 点击角色进入预览
2. 切换到 **Animations** 标签，随便选一个动画（如 Idle）
3. 点击右侧 **Download** 按钮
4. 设置如下：
   - Format: **FBX Binary(.fbx)**
   - Skin: **With Skin** ← 必须选这个
   - Frames per Second: 30
   - Keyframe Reduction: none
5. 点击 Download，重命名文件放入 `characters/`

---

## 第二部分：下载 5 个动画（只需下载一次，放入 animations/ 文件夹）

任选上面任意一个角色，切换到 **Animations** 标签，搜索以下动画：

| 搜索词 | 选择哪个 | 文件重命名为 |
|--------|----------|------------|
| `Walking` | **Walking** (第一个，标准走路) | `Walking.fbx` |
| `Running` | **Running** (标准跑步，非sprint) | `Running.fbx` |
| `Breathing Idle` | **Breathing Idle** | `Idle.fbx` |
| `Soccer Kick` | **Soccer Kick** (踢球动作) | `SoccerKick.fbx` |
| `Cheering` 或 `Celebrating` | **Cheering** 或 **Victory Idle** | `Celebrating.fbx` |

### 每个动画的下载设置：

1. 搜索动画名，点击选中
2. 点击 **Download** 按钮
3. 设置如下：
   - Format: **FBX Binary(.fbx)**
   - Skin: **Without Skin** ← 动画不需要皮肤
   - Frames per Second: 30
   - Keyframe Reduction: none
4. 点击 Download，重命名放入 `animations/`

---

## 下载完成后的目录结构

```
downloads/
  characters/
    01_Remy.fbx
    02_James.fbx
    03_Ty.fbx
    04_Mutant.fbx
    05_Bryce.fbx
    06_Mremireh.fbx
    07_Yaku.fbx
    08_Prisoner.fbx
  animations/
    Walking.fbx
    Running.fbx
    Idle.fbx
    SoccerKick.fbx
    Celebrating.fbx
```

---

## 下载完成后运行转换脚本

确认 Blender 已安装（https://www.blender.org/download/，免费），然后：

```bash
# macOS / Linux
/Applications/Blender.app/Contents/MacOS/Blender --background --python backend/scripts/mixamo_to_glb.py

# Windows
"C:\Program Files\Blender Foundation\Blender 4.x\blender.exe" --background --python backend/scripts/mixamo_to_glb.py
```

脚本会自动：
1. 把 8 个角色 + 5 个动画合并
2. 输出 player1.glb ~ player8.glb 到 output/
3. 复制到 backend/static/players/

全程大约 3~5 分钟。
