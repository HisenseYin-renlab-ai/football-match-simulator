"""
Ready Player Me 批量生成22名球员3D头像脚本。

用法：
    cd backend
    RPM_API_KEY=你的key python3 scripts/generate_avatars.py

运行后会把每名首发球员的 avatar_url 写入数据库。
"""
import os
import sys
import json
import time
import sqlite3
import requests

API_KEY = os.environ.get("RPM_API_KEY", "")
if not API_KEY:
    print("❌ 请先设置环境变量 RPM_API_KEY")
    print("   用法：RPM_API_KEY=你的key python3 scripts/generate_avatars.py")
    sys.exit(1)

BASE = "https://api.readyplayer.me/v2"
HEADERS = {
    "X-API-Key": API_KEY,
    "Content-Type": "application/json",
}

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "db.sqlite")

# 按球员属性定义外观原型，让22人各有差异
# skin: 1=最浅 10=最深；hair 颜色；体型
ARCHETYPES = [
    {"skin": 1,  "hair": "#1a0a00", "beard": False, "body": "athletic"},   # 白皙黑发
    {"skin": 2,  "hair": "#3b1f0a", "beard": False, "body": "slim"},
    {"skin": 2,  "hair": "#6b3a1f", "beard": True,  "body": "athletic"},
    {"skin": 3,  "hair": "#2c1a0a", "beard": False, "body": "muscular"},
    {"skin": 3,  "hair": "#8b6914", "beard": False, "body": "slim"},       # 金发
    {"skin": 3,  "hair": "#b8860b", "beard": True,  "body": "athletic"},
    {"skin": 4,  "hair": "#1a0a00", "beard": False, "body": "muscular"},
    {"skin": 4,  "hair": "#4a3728", "beard": True,  "body": "athletic"},
    {"skin": 5,  "hair": "#1a0a00", "beard": False, "body": "slim"},       # 棕色皮肤
    {"skin": 5,  "hair": "#2c1a0a", "beard": True,  "body": "muscular"},
    {"skin": 6,  "hair": "#1a0a00", "beard": False, "body": "athletic"},
    {"skin": 6,  "hair": "#0a0a0a", "beard": True,  "body": "slim"},
    {"skin": 7,  "hair": "#0a0a0a", "beard": False, "body": "muscular"},   # 深棕
    {"skin": 7,  "hair": "#1a0a00", "beard": True,  "body": "athletic"},
    {"skin": 8,  "hair": "#0a0a0a", "beard": False, "body": "slim"},
    {"skin": 8,  "hair": "#0a0a0a", "beard": True,  "body": "muscular"},
    {"skin": 9,  "hair": "#0a0a0a", "beard": False, "body": "athletic"},   # 深色皮肤
    {"skin": 9,  "hair": "#0a0a0a", "beard": True,  "body": "slim"},
    {"skin": 10, "hair": "#0a0a0a", "beard": False, "body": "muscular"},
    {"skin": 10, "hair": "#0a0a0a", "beard": True,  "body": "athletic"},
    {"skin": 2,  "hair": "#c0c0c0", "beard": False, "body": "slim"},       # 白发（老将）
    {"skin": 3,  "hair": "#8b0000", "beard": False, "body": "athletic"},   # 红发
]

SKIN_COLORS = {
    1:  "#ffe0bd", 2:  "#f1c27d", 3:  "#e0ac69",
    4:  "#c68642", 5:  "#8d5524", 6:  "#7a4419",
    7:  "#6b3a2a", 8:  "#5c2e00", 9:  "#4a1c00", 10: "#3b0d00",
}


def get_templates():
    r = requests.get(f"{BASE}/avatars/templates", headers=HEADERS, timeout=15)
    r.raise_for_status()
    return r.json().get("data", [])


def create_draft(template_id: str) -> str:
    r = requests.post(
        f"{BASE}/avatars/templates/{template_id}",
        headers=HEADERS,
        json={"partner": ""},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()["data"]["id"]


def customize(avatar_id: str, arch: dict):
    skin_hex = SKIN_COLORS[arch["skin"]]
    payload = {
        "data": {
            "assets": {
                "skinColor": skin_hex,
                "hairColor": arch["hair"],
            }
        }
    }
    r = requests.patch(
        f"{BASE}/avatars/{avatar_id}",
        headers=HEADERS,
        json=payload,
        timeout=15,
    )
    r.raise_for_status()


def save_avatar(avatar_id: str) -> str:
    r = requests.put(
        f"{BASE}/avatars/{avatar_id}",
        headers=HEADERS,
        timeout=15,
    )
    r.raise_for_status()
    glb_url = f"https://models.readyplayer.me/{avatar_id}.glb"
    return glb_url


def main():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    players = conn.execute(
        "SELECT id, full_name, name_zh FROM players WHERE is_starter=1 ORDER BY id"
    ).fetchall()

    print(f"找到 {len(players)} 名首发球员，开始生成头像...")

    templates = get_templates()
    if not templates:
        print("❌ 获取模板失败，请检查 API Key 是否正确")
        sys.exit(1)

    print(f"可用模板数：{len(templates)}")

    for i, player in enumerate(players):
        arch = ARCHETYPES[i % len(ARCHETYPES)]
        template = templates[i % len(templates)]

        print(f"[{i+1}/{len(players)}] {player['name_zh']} ({player['full_name']}) ...", end=" ", flush=True)

        try:
            avatar_id = create_draft(template["id"])
            customize(avatar_id, arch)
            glb_url = save_avatar(avatar_id)

            conn.execute(
                "UPDATE players SET photo_url=? WHERE id=?",
                (glb_url, player["id"])
            )
            conn.commit()
            print(f"✅ {glb_url}")
        except Exception as e:
            print(f"❌ 失败: {e}")

        time.sleep(0.5)  # 避免触发频率限制

    conn.close()
    print("\n🎉 完成！所有球员头像已写入数据库。")
    print("重启后端服务后刷新页面即可看到新人物模型。")


if __name__ == "__main__":
    main()
