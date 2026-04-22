"""
Mixamo → GLB 批量转换脚本
用法：blender --background --python mixamo_to_glb.py

目录结构要求：
  downloads/
    characters/   ← 放 8 个角色 FBX（带皮肤，T-Pose）
    animations/   ← 放 5 个动画 FBX（无皮肤）
  output/         ← 自动生成，存放 player1.glb ~ player8.glb
"""

import bpy
import os
import sys

# ─── 路径配置（根据你的实际目录修改这3行）────────────────────────
SCRIPT_DIR   = os.path.dirname(os.path.abspath(__file__))
CHAR_DIR     = os.path.join(SCRIPT_DIR, "downloads", "characters")
ANIM_DIR     = os.path.join(SCRIPT_DIR, "downloads", "animations")
OUTPUT_DIR   = os.path.join(SCRIPT_DIR, "output")
PLAYERS_DIR  = os.path.join(SCRIPT_DIR, "..", "static", "players")
# ────────────────────────────────────────────────────────────────

# 动画文件名 → GLB 内的 Action 名（与前端代码保持一致）
ANIM_MAP = {
    "Walking.fbx":     "HumanArmature|Man_Walk",
    "Running.fbx":     "HumanArmature|Man_Run",
    "Idle.fbx":        "HumanArmature|Man_Idle",
    "SoccerKick.fbx":  "HumanArmature|Man_Kick",
    "Celebrating.fbx": "HumanArmature|Man_Clapping",
}


def log(msg):
    print(f"[mixamo_to_glb] {msg}", flush=True)


def clear_scene():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for action in list(bpy.data.actions):
        bpy.data.actions.remove(action)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)
    for arm in list(bpy.data.armatures):
        bpy.data.armatures.remove(arm)


def import_fbx(path):
    before = set(bpy.data.objects.keys())
    bpy.ops.import_scene.fbx(filepath=path, use_anim=True, ignore_leaf_bones=True,
                              force_connect_children=False, automatic_bone_orientation=False)
    after = set(bpy.data.objects.keys())
    return [bpy.data.objects[k] for k in (after - before)]


def get_armature(objects):
    for obj in objects:
        if obj.type == 'ARMATURE':
            return obj
    return None


def delete_objects(objects):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    bpy.ops.object.delete(use_global=False)


def process_character(char_fbx_path, output_glb_path):
    clear_scene()
    log(f"导入角色: {os.path.basename(char_fbx_path)}")

    char_objects = import_fbx(char_fbx_path)
    char_arm = get_armature(char_objects)
    if not char_arm:
        log(f"ERROR: {char_fbx_path} 中找不到骨骼，跳过")
        return False

    if not char_arm.animation_data:
        char_arm.animation_data_create()

    # 清除角色自带的默认动作（T-Pose 动画）
    char_arm.animation_data.action = None

    collected_actions = []

    for anim_filename, action_name in ANIM_MAP.items():
        anim_path = os.path.join(ANIM_DIR, anim_filename)
        if not os.path.exists(anim_path):
            log(f"  警告: 找不到动画文件 {anim_filename}，跳过")
            continue

        log(f"  合并动画: {anim_filename} → {action_name}")
        anim_objects = import_fbx(anim_path)
        anim_arm = get_armature(anim_objects)

        if anim_arm and anim_arm.animation_data and anim_arm.animation_data.action:
            src_action = anim_arm.animation_data.action

            # 复制 action 到角色骨骼名下
            new_action = src_action.copy()
            new_action.name = action_name
            new_action.use_fake_user = True
            collected_actions.append(new_action)
        else:
            log(f"  警告: {anim_filename} 中没有找到动作数据")

        delete_objects(anim_objects)

    if not collected_actions:
        log("ERROR: 没有合并到任何动画，跳过该角色")
        return False

    # 把所有 action 推进 NLA（GLB 导出时按 NLA tracks 打包）
    for action in collected_actions:
        char_arm.animation_data.action = action
        track = char_arm.animation_data.nla_tracks.new()
        track.name = action.name
        strip = track.strips.new(action.name, int(action.frame_range[0]), action)
        strip.name = action.name

    # 导出前清空当前 action，让 NLA 完全控制
    char_arm.animation_data.action = None

    # 选中所有角色对象准备导出
    bpy.ops.object.select_all(action='DESELECT')
    for obj in char_objects:
        obj.select_set(True)

    os.makedirs(os.path.dirname(output_glb_path), exist_ok=True)

    bpy.ops.export_scene.gltf(
        filepath=output_glb_path,
        export_format='GLB',
        use_selection=True,
        export_animations=True,
        export_nla_strips=True,
        export_nla_strips_merged_animation_name="",
        export_current_frame=False,
        export_skins=True,
        export_morph=True,
        export_apply=False,
    )
    log(f"  ✓ 导出完成: {output_glb_path}")
    return True


def copy_to_players(output_dir, players_dir):
    import shutil
    os.makedirs(players_dir, exist_ok=True)
    glb_files = sorted(f for f in os.listdir(output_dir) if f.endswith('.glb'))
    for i, glb in enumerate(glb_files, 1):
        src = os.path.join(output_dir, glb)
        dst = os.path.join(players_dir, f"player{i}.glb")
        shutil.copy2(src, dst)
        log(f"复制: {glb} → player{i}.glb")


def main():
    if not os.path.isdir(CHAR_DIR):
        log(f"ERROR: 角色目录不存在: {CHAR_DIR}")
        sys.exit(1)
    if not os.path.isdir(ANIM_DIR):
        log(f"ERROR: 动画目录不存在: {ANIM_DIR}")
        sys.exit(1)

    char_files = sorted(
        f for f in os.listdir(CHAR_DIR)
        if f.lower().endswith('.fbx')
    )

    if not char_files:
        log(f"ERROR: {CHAR_DIR} 中没有找到 FBX 文件")
        sys.exit(1)

    log(f"找到 {len(char_files)} 个角色，开始处理...")
    success = 0

    for i, char_file in enumerate(char_files, 1):
        char_path = os.path.join(CHAR_DIR, char_file)
        out_path = os.path.join(OUTPUT_DIR, f"player{i}.glb")
        log(f"\n[{i}/{len(char_files)}] {char_file}")
        if process_character(char_path, out_path):
            success += 1

    log(f"\n全部完成：{success}/{len(char_files)} 个角色成功导出")

    if success > 0:
        log("正在复制到 backend/static/players/...")
        copy_to_players(OUTPUT_DIR, PLAYERS_DIR)
        log("✓ 全部复制完毕")


main()
