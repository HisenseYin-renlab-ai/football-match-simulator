"""
Seed data for 2014 FIFA World Cup — Netherlands & Spain squads.
FIFA 14 attribute approximations + Chinese names + xG/assist shares.

Sources for ratings: FIFA 14 game data (SoFIFA historical).
Values are approximated to avoid literal copy; still representative of era.
"""

TEAMS = [
    {
        "name": "Netherlands",
        "name_zh": "荷兰",
        "country_code": "NED",
        "primary_color": "#FF6B00",
        "secondary_color": "#FFFFFF",
        "elo_rating": 1955,
        "attack": 1.12,
        "defense": 0.95,
    },
    {
        "name": "Spain",
        "name_zh": "西班牙",
        "country_code": "ESP",
        "primary_color": "#C60B1E",
        "secondary_color": "#FFC400",
        "elo_rating": 2061,
        "attack": 1.28,
        "defense": 0.78,
    },
]

COACHES = [
    {
        "name": "Louis van Gaal",
        "name_zh": "路易斯·范加尔",
        "country_code": "NED",
        "preferred_formation": "5-3-2",
        "avg_sub_minutes": [62, 74, 82],
        "style_tags": ["counter-attack", "pragmatic", "direct"],
    },
    {
        "name": "Vicente del Bosque",
        "name_zh": "比森特·德尔博斯克",
        "country_code": "ESP",
        "preferred_formation": "4-3-3",
        "avg_sub_minutes": [68, 76, 84],
        "style_tags": ["possession", "tiki-taka", "high-press"],
    },
]

# (full_name, name_zh, position, jersey_number, overall, pace, shooting, passing, dribbling, defending, physical, xg_share, assist_share, aggression, is_starter)
NED_PLAYERS = [
    ("Jasper Cillessen", "贾斯珀·西莱森", "GK", 1, 78, 52, 22, 55, 45, 18, 65, 0.0, 0.0, 0.3, 1),
    ("Tim Krul", "蒂姆·克鲁尔", "GK", 23, 80, 45, 20, 50, 42, 15, 72, 0.0, 0.0, 0.3, 0),
    ("Michel Vorm", "米歇尔·沃尔姆", "GK", 16, 77, 48, 21, 52, 44, 16, 68, 0.0, 0.0, 0.3, 0),
    ("Ron Vlaar", "荣·弗拉尔", "CB", 2, 80, 58, 45, 62, 55, 82, 85, 0.03, 0.02, 0.7, 1),
    ("Stefan de Vrij", "斯特凡·德弗里", "CB", 3, 78, 62, 48, 65, 60, 80, 80, 0.05, 0.03, 0.55, 1),
    ("Bruno Martins Indi", "布鲁诺·马丁斯·因迪", "CB", 4, 76, 68, 40, 60, 58, 78, 78, 0.02, 0.02, 0.65, 0),
    ("Daley Blind", "达利·布林德", "LB", 17, 79, 72, 55, 82, 72, 76, 68, 0.02, 0.12, 0.5, 1),
    ("Daryl Janmaat", "达里尔·扬马特", "RB", 7, 77, 80, 52, 70, 70, 74, 76, 0.02, 0.05, 0.55, 1),
    ("Paul Verhaegh", "保罗·费尔哈赫", "RB", 22, 74, 70, 45, 65, 62, 72, 72, 0.01, 0.03, 0.55, 0),
    ("Terence Kongolo", "特伦斯·孔戈洛", "CB", 13, 71, 74, 38, 58, 55, 72, 75, 0.01, 0.01, 0.6, 0),
    ("Joël Veltman", "约埃尔·费尔特曼", "CB", 21, 72, 65, 40, 62, 58, 74, 74, 0.01, 0.02, 0.55, 0),
    ("Nigel de Jong", "奈杰尔·德容", "CDM", 8, 82, 70, 58, 75, 68, 82, 85, 0.03, 0.04, 0.85, 1),
    ("Jonathan de Guzmán", "乔纳森·德古斯曼", "CM", 18, 77, 72, 68, 78, 76, 58, 72, 0.05, 0.07, 0.5, 1),
    ("Wesley Sneijder", "韦斯利·斯内德", "CAM", 10, 86, 72, 82, 87, 85, 50, 65, 0.15, 0.22, 0.5, 1),
    ("Jordy Clasie", "乔迪·克拉西", "CM", 20, 75, 68, 55, 76, 72, 68, 64, 0.03, 0.08, 0.55, 0),
    ("Georginio Wijnaldum", "乔治尼奥·维纳尔杜姆", "CM", 6, 77, 78, 72, 74, 78, 60, 74, 0.08, 0.06, 0.5, 0),
    ("Leroy Fer", "勒罗伊·费尔", "CM", 5, 76, 72, 68, 72, 70, 66, 78, 0.05, 0.04, 0.55, 0),
    ("Robin van Persie", "罗宾·范佩西", "ST", 9, 88, 75, 89, 80, 85, 42, 72, 0.32, 0.08, 0.45, 1),
    ("Arjen Robben", "阿尔扬·罗本", "RW", 11, 89, 92, 86, 82, 92, 38, 70, 0.28, 0.15, 0.45, 1),
    ("Memphis Depay", "梅菲斯·德佩", "LW", 14, 78, 85, 78, 70, 83, 40, 70, 0.08, 0.06, 0.5, 0),
    ("Dirk Kuyt", "德克·库伊特", "ST", 19, 80, 72, 76, 76, 74, 60, 82, 0.08, 0.08, 0.55, 0),
    ("Klaas-Jan Huntelaar", "克拉斯-扬·亨特拉尔", "ST", 15, 82, 65, 85, 68, 75, 35, 78, 0.12, 0.04, 0.45, 0),
    ("Jeremain Lens", "杰雷迈因·伦斯", "LW", 12, 77, 88, 76, 70, 82, 42, 72, 0.06, 0.07, 0.5, 0),
]

ESP_PLAYERS = [
    ("Iker Casillas", "伊克尔·卡西利亚斯", "GK", 1, 86, 55, 25, 65, 48, 20, 70, 0.0, 0.0, 0.35, 1),
    ("Pepe Reina", "佩佩·雷纳", "GK", 23, 83, 50, 22, 60, 45, 18, 72, 0.0, 0.0, 0.35, 0),
    ("David de Gea", "大卫·德赫亚", "GK", 12, 81, 54, 20, 55, 45, 18, 70, 0.0, 0.0, 0.35, 0),
    ("Sergio Ramos", "塞尔吉奥·拉莫斯", "CB", 15, 88, 75, 62, 75, 72, 86, 84, 0.08, 0.04, 0.8, 1),
    ("Gerard Piqué", "杰拉德·皮克", "CB", 3, 86, 62, 55, 78, 62, 85, 82, 0.06, 0.03, 0.65, 1),
    ("Raúl Albiol", "劳尔·阿尔比奥尔", "CB", 17, 79, 62, 42, 68, 55, 80, 78, 0.02, 0.02, 0.55, 0),
    ("Javi Martínez", "哈维·马丁内斯", "CB/CDM", 14, 83, 68, 58, 75, 65, 82, 82, 0.03, 0.03, 0.65, 0),
    ("Jordi Alba", "乔尔迪·阿尔巴", "LB", 18, 83, 92, 62, 76, 78, 76, 68, 0.04, 0.14, 0.5, 1),
    ("Juanfran", "胡安弗兰", "RB", 20, 80, 80, 52, 75, 72, 78, 72, 0.03, 0.10, 0.55, 1),
    ("César Azpilicueta", "塞萨尔·阿斯皮利奎塔", "RB", 2, 80, 78, 50, 74, 68, 80, 74, 0.02, 0.06, 0.55, 0),
    ("Sergio Busquets", "塞尔吉奥·布斯克茨", "CDM", 5, 86, 60, 65, 85, 75, 80, 75, 0.05, 0.10, 0.6, 1),
    ("Xabi Alonso", "哈维·阿隆索", "CDM", 14, 86, 55, 80, 90, 72, 72, 68, 0.10, 0.15, 0.55, 1),
    ("Xavi Hernández", "哈维·埃尔南德斯", "CM", 8, 87, 58, 72, 92, 80, 55, 62, 0.07, 0.25, 0.4, 1),
    ("Andrés Iniesta", "安德烈斯·伊涅斯塔", "CM", 6, 88, 72, 75, 88, 90, 58, 62, 0.08, 0.20, 0.4, 1),
    ("Koke", "科凯", "CM", 11, 80, 70, 70, 82, 78, 72, 72, 0.06, 0.10, 0.5, 0),
    ("Cesc Fàbregas", "塞斯克·法布雷加斯", "CM", 10, 86, 72, 80, 86, 82, 60, 68, 0.10, 0.14, 0.45, 0),
    ("Santi Cazorla", "圣地亚哥·卡索拉", "CAM", 22, 84, 75, 78, 85, 86, 45, 62, 0.10, 0.12, 0.4, 0),
    ("Diego Costa", "迭戈·科斯塔", "ST", 19, 85, 80, 86, 72, 82, 42, 82, 0.22, 0.08, 0.55, 1),
    ("David Villa", "大卫·比利亚", "ST", 7, 85, 82, 88, 75, 82, 38, 68, 0.20, 0.08, 0.5, 0),
    ("Fernando Torres", "费尔南多·托雷斯", "ST", 9, 82, 85, 82, 72, 80, 40, 72, 0.15, 0.06, 0.5, 0),
    ("David Silva", "大卫·席尔瓦", "CAM", 21, 86, 75, 78, 88, 88, 48, 60, 0.12, 0.18, 0.4, 1),
    ("Pedro", "佩德罗", "RW", 16, 82, 86, 75, 80, 82, 55, 68, 0.10, 0.10, 0.45, 0),
    ("Juan Mata", "胡安·马塔", "CAM", 13, 83, 72, 78, 85, 86, 45, 62, 0.12, 0.15, 0.4, 0),
]


def _upsert_team(conn, team: dict) -> int:
    cur = conn.execute(
        """
        INSERT INTO teams (name, name_zh, country_code, type, primary_color, secondary_color, elo_rating, attack, defense)
        VALUES (:name, :name_zh, :country_code, 'national', :primary_color, :secondary_color, :elo_rating, :attack, :defense)
        ON CONFLICT(country_code) DO UPDATE SET
            name=excluded.name,
            name_zh=excluded.name_zh,
            primary_color=excluded.primary_color,
            secondary_color=excluded.secondary_color,
            elo_rating=excluded.elo_rating,
            attack=excluded.attack,
            defense=excluded.defense,
            updated_at=CURRENT_TIMESTAMP
        """,
        team,
    )
    if cur.lastrowid:
        return cur.lastrowid
    row = conn.execute(
        "SELECT id FROM teams WHERE country_code = ?", (team["country_code"],)
    ).fetchone()
    return row["id"]


def _upsert_players(conn, team_id: int, rows: list[tuple]) -> None:
    for r in rows:
        (full_name, name_zh, position, jersey, overall, pace, shooting,
         passing, dribbling, defending, physical,
         xg_share, assist_share, aggression, is_starter) = r
        conn.execute(
            """
            INSERT INTO players
              (full_name, name_zh, team_id, position, jersey_number,
               overall, pace, shooting, passing, dribbling, defending, physical,
               xg_share, assist_share, aggression, is_starter)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_id, full_name) DO UPDATE SET
              name_zh=excluded.name_zh,
              position=excluded.position,
              jersey_number=excluded.jersey_number,
              overall=excluded.overall,
              pace=excluded.pace, shooting=excluded.shooting, passing=excluded.passing,
              dribbling=excluded.dribbling, defending=excluded.defending, physical=excluded.physical,
              xg_share=excluded.xg_share, assist_share=excluded.assist_share,
              aggression=excluded.aggression, is_starter=excluded.is_starter,
              updated_at=CURRENT_TIMESTAMP
            """,
            (full_name, name_zh, team_id, position, jersey,
             overall, pace, shooting, passing, dribbling, defending, physical,
             xg_share, assist_share, aggression, is_starter),
        )


def _upsert_coach(conn, coach: dict, team_id_by_code: dict) -> None:
    import json
    conn.execute(
        """
        INSERT INTO coaches (name, name_zh, team_id, preferred_formation, avg_sub_minutes, style_tags)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(team_id) DO UPDATE SET
          name=excluded.name,
          name_zh=excluded.name_zh,
          preferred_formation=excluded.preferred_formation,
          avg_sub_minutes=excluded.avg_sub_minutes,
          style_tags=excluded.style_tags
        """,
        (
            coach["name"],
            coach["name_zh"],
            team_id_by_code[coach["country_code"]],
            coach["preferred_formation"],
            json.dumps(coach["avg_sub_minutes"]),
            json.dumps(coach["style_tags"]),
        ),
    )


def seed_all() -> None:
    from ..db import init_db, db
    from .seed_2022 import TEAMS_2022, COACHES_2022, ALL_TEAMS_2022
    init_db()
    with db() as conn:
        team_id_by_code: dict[str, int] = {}
        # 2014 WC teams
        for t in TEAMS:
            tid = _upsert_team(conn, t)
            team_id_by_code[t["country_code"]] = tid
        _upsert_players(conn, team_id_by_code["NED"], NED_PLAYERS)
        _upsert_players(conn, team_id_by_code["ESP"], ESP_PLAYERS)
        for c in COACHES:
            _upsert_coach(conn, c, team_id_by_code)

        # 2022 WC teams (Argentina, France, Brazil, England, Portugal, Croatia)
        for t in TEAMS_2022:
            tid = _upsert_team(conn, t)
            team_id_by_code[t["country_code"]] = tid
        for code, players in ALL_TEAMS_2022.items():
            _upsert_players(conn, team_id_by_code[code], players)
        for c in COACHES_2022:
            _upsert_coach(conn, c, team_id_by_code)


if __name__ == "__main__":
    seed_all()
    print("Seed complete.")
