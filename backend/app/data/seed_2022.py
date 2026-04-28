"""Seed data for 2022 FIFA World Cup — additional national teams.

Teams: Argentina (champions), France (RU), Brazil, England, Portugal, Croatia.
Stats are FIFA 23-era approximations based on public ratings.
"""

TEAMS_2022 = [
    {
        "name": "Argentina", "name_zh": "阿根廷", "country_code": "ARG",
        "primary_color": "#75AADB", "secondary_color": "#FFFFFF",
        "elo_rating": 2118, "attack": 1.30, "defense": 0.82,
    },
    {
        "name": "France", "name_zh": "法国", "country_code": "FRA",
        "primary_color": "#0055A4", "secondary_color": "#FFFFFF",
        "elo_rating": 2105, "attack": 1.32, "defense": 0.80,
    },
    {
        "name": "Brazil", "name_zh": "巴西", "country_code": "BRA",
        "primary_color": "#FEDF00", "secondary_color": "#009C3B",
        "elo_rating": 2095, "attack": 1.28, "defense": 0.85,
    },
    {
        "name": "England", "name_zh": "英格兰", "country_code": "ENG",
        "primary_color": "#FFFFFF", "secondary_color": "#CE1124",
        "elo_rating": 2025, "attack": 1.18, "defense": 0.88,
    },
    {
        "name": "Portugal", "name_zh": "葡萄牙", "country_code": "POR",
        "primary_color": "#006600", "secondary_color": "#FF0000",
        "elo_rating": 2030, "attack": 1.22, "defense": 0.86,
    },
    {
        "name": "Croatia", "name_zh": "克罗地亚", "country_code": "CRO",
        "primary_color": "#FF0000", "secondary_color": "#FFFFFF",
        "elo_rating": 1985, "attack": 1.10, "defense": 0.92,
    },
]

COACHES_2022 = [
    {"name": "Lionel Scaloni", "name_zh": "斯卡洛尼", "country_code": "ARG",
     "preferred_formation": "4-3-3", "avg_sub_minutes": [65, 75, 84],
     "style_tags": ["counter-attack", "compact-defense", "messi-centric"]},
    {"name": "Didier Deschamps", "name_zh": "德尚", "country_code": "FRA",
     "preferred_formation": "4-2-3-1", "avg_sub_minutes": [62, 75, 85],
     "style_tags": ["pragmatic", "fast-counter", "physical"]},
    {"name": "Tite", "name_zh": "蒂特", "country_code": "BRA",
     "preferred_formation": "4-3-3", "avg_sub_minutes": [60, 72, 80],
     "style_tags": ["possession", "fluid-attack", "samba"]},
    {"name": "Gareth Southgate", "name_zh": "索斯盖特", "country_code": "ENG",
     "preferred_formation": "4-3-3", "avg_sub_minutes": [65, 75, 85],
     "style_tags": ["organized", "set-piece-strong", "wide-play"]},
    {"name": "Fernando Santos", "name_zh": "桑托斯", "country_code": "POR",
     "preferred_formation": "4-3-3", "avg_sub_minutes": [65, 75, 84],
     "style_tags": ["balanced", "counter-attack", "wing-play"]},
    {"name": "Zlatko Dalić", "name_zh": "达利奇", "country_code": "CRO",
     "preferred_formation": "4-3-3", "avg_sub_minutes": [70, 80, 88],
     "style_tags": ["midfield-control", "possession", "veteran-experience"]},
]

# Format: (full_name, name_zh, position, jersey, ovr, pac, sho, pas, dri, def, phy, xg, ast, agg, starter)

ARG_PLAYERS = [
    ("Emiliano Martínez", "埃米利亚诺·马丁内斯", "GK", 23, 87, 60, 25, 70, 50, 22, 78, 0.0, 0.0, 0.4, 1),
    ("Franco Armani", "弗朗哥·阿尔马尼", "GK", 12, 82, 55, 22, 65, 48, 20, 75, 0.0, 0.0, 0.4, 0),
    ("Cristian Romero", "克里斯蒂安·罗梅罗", "CB", 13, 83, 75, 50, 70, 65, 86, 84, 0.04, 0.03, 0.75, 1),
    ("Nicolás Otamendi", "尼古拉斯·奥塔门迪", "CB", 19, 81, 65, 50, 72, 62, 84, 86, 0.04, 0.02, 0.78, 1),
    ("Lisandro Martínez", "利桑德罗·马丁内斯", "CB", 25, 83, 72, 48, 75, 68, 84, 80, 0.05, 0.03, 0.75, 0),
    ("Nicolás Tagliafico", "尼古拉斯·塔利亚菲科", "LB", 3, 80, 80, 55, 76, 72, 80, 76, 0.03, 0.10, 0.55, 1),
    ("Marcos Acuña", "马尔科斯·阿库尼亚", "LB", 8, 82, 84, 60, 78, 76, 80, 78, 0.04, 0.12, 0.55, 0),
    ("Nahuel Molina", "纳韦尔·莫利纳", "RB", 26, 78, 82, 55, 75, 75, 76, 72, 0.04, 0.10, 0.55, 1),
    ("Rodrigo De Paul", "罗德里戈·德保罗", "CM", 7, 84, 78, 70, 84, 82, 76, 80, 0.07, 0.12, 0.65, 1),
    ("Enzo Fernández", "恩佐·费尔南德斯", "CM", 24, 82, 76, 72, 86, 80, 75, 78, 0.08, 0.14, 0.6, 1),
    ("Alexis Mac Allister", "亚历克西斯·麦卡利斯特", "CM", 20, 82, 75, 78, 84, 80, 70, 76, 0.10, 0.16, 0.55, 1),
    ("Leandro Paredes", "莱安德罗·帕雷德斯", "CDM", 5, 81, 60, 70, 85, 76, 75, 72, 0.06, 0.10, 0.65, 0),
    ("Lionel Messi", "莱昂内尔·梅西", "CAM", 10, 91, 80, 90, 92, 95, 38, 65, 0.30, 0.28, 0.4, 1),
    ("Ángel Di María", "安赫尔·迪马利亚", "RW", 11, 84, 84, 80, 86, 88, 50, 70, 0.18, 0.22, 0.45, 1),
    ("Julián Álvarez", "胡利安·阿尔瓦雷斯", "ST", 9, 82, 86, 84, 78, 84, 50, 75, 0.22, 0.10, 0.5, 1),
    ("Lautaro Martínez", "劳塔罗·马丁内斯", "ST", 22, 84, 86, 88, 76, 84, 45, 80, 0.26, 0.08, 0.5, 0),
]

FRA_PLAYERS = [
    ("Hugo Lloris", "于戈·洛里斯", "GK", 1, 83, 60, 25, 65, 50, 20, 75, 0.0, 0.0, 0.4, 1),
    ("Steve Mandanda", "斯蒂夫·曼丹达", "GK", 16, 78, 55, 22, 60, 45, 18, 72, 0.0, 0.0, 0.4, 0),
    ("Raphaël Varane", "拉斐尔·瓦拉内", "CB", 4, 85, 78, 50, 75, 65, 86, 84, 0.05, 0.03, 0.7, 1),
    ("Dayot Upamecano", "达约·乌帕梅卡诺", "CB", 18, 82, 80, 50, 72, 65, 84, 86, 0.04, 0.03, 0.75, 1),
    ("Ibrahima Konaté", "伊布拉伊马·科纳特", "CB", 24, 80, 80, 45, 70, 62, 82, 88, 0.04, 0.02, 0.7, 0),
    ("Theo Hernández", "特奥·埃尔南德斯", "LB", 22, 84, 90, 68, 80, 82, 76, 76, 0.06, 0.14, 0.55, 1),
    ("Lucas Hernández", "卢卡斯·埃尔南德斯", "LB", 21, 84, 85, 60, 78, 76, 84, 82, 0.04, 0.08, 0.65, 0),
    ("Jules Koundé", "于勒斯·孔德", "RB", 5, 82, 84, 50, 75, 72, 84, 78, 0.04, 0.06, 0.6, 1),
    ("Aurélien Tchouaméni", "奥雷利安·楚阿梅尼", "CDM", 8, 84, 75, 70, 82, 76, 84, 84, 0.06, 0.08, 0.7, 1),
    ("Adrien Rabiot", "阿德里安·拉比奥", "CM", 14, 80, 70, 70, 80, 76, 76, 80, 0.06, 0.08, 0.6, 1),
    ("Antoine Griezmann", "安托万·格列兹曼", "CAM", 7, 84, 76, 84, 86, 86, 60, 70, 0.18, 0.22, 0.5, 1),
    ("Youssouf Fofana", "尤瑟夫·福法纳", "CM", 13, 78, 76, 65, 78, 75, 78, 80, 0.05, 0.06, 0.6, 0),
    ("Kylian Mbappé", "基利安·姆巴佩", "LW", 10, 91, 97, 88, 80, 92, 36, 78, 0.32, 0.18, 0.5, 1),
    ("Olivier Giroud", "奥利维尔·吉鲁", "ST", 9, 78, 60, 84, 70, 70, 38, 84, 0.20, 0.06, 0.5, 1),
    ("Ousmane Dembélé", "乌斯曼·登贝莱", "RW", 11, 84, 90, 78, 78, 90, 40, 72, 0.20, 0.20, 0.45, 1),
    ("Randal Kolo Muani", "兰达尔·科洛穆阿尼", "ST", 12, 78, 88, 80, 72, 80, 38, 78, 0.18, 0.10, 0.5, 0),
]

BRA_PLAYERS = [
    ("Alisson", "阿利松", "GK", 1, 89, 65, 25, 75, 55, 25, 80, 0.0, 0.0, 0.4, 1),
    ("Ederson", "埃德森", "GK", 23, 88, 70, 30, 86, 62, 28, 80, 0.0, 0.0, 0.4, 0),
    ("Marquinhos", "马尔基尼奥斯", "CB", 4, 87, 78, 50, 80, 72, 87, 84, 0.05, 0.04, 0.7, 1),
    ("Thiago Silva", "蒂亚戈·席尔瓦", "CB", 3, 85, 65, 50, 82, 72, 88, 80, 0.05, 0.03, 0.7, 1),
    ("Éder Militão", "埃德尔·米利唐", "CB", 14, 84, 84, 50, 75, 70, 86, 84, 0.05, 0.03, 0.7, 0),
    ("Alex Sandro", "亚历克斯·桑德罗", "LB", 12, 82, 78, 60, 78, 78, 78, 78, 0.04, 0.10, 0.55, 1),
    ("Danilo", "达尼洛", "RB", 2, 80, 78, 55, 78, 75, 80, 78, 0.04, 0.08, 0.55, 1),
    ("Dani Alves", "达尼·阿尔维斯", "RB", 22, 78, 70, 58, 82, 80, 75, 75, 0.04, 0.12, 0.5, 0),
    ("Casemiro", "卡塞米罗", "CDM", 5, 87, 70, 75, 82, 78, 88, 86, 0.08, 0.06, 0.85, 1),
    ("Lucas Paquetá", "卢卡斯·帕奎塔", "CM", 7, 82, 78, 76, 84, 84, 65, 76, 0.10, 0.14, 0.55, 1),
    ("Bruno Guimarães", "布鲁诺·吉马良斯", "CM", 17, 82, 75, 72, 84, 80, 78, 80, 0.08, 0.10, 0.6, 0),
    ("Neymar", "内马尔", "CAM", 10, 89, 86, 84, 86, 95, 40, 65, 0.24, 0.24, 0.4, 1),
    ("Vinícius Júnior", "维尼修斯·儒尼奥尔", "LW", 20, 86, 95, 80, 78, 92, 40, 72, 0.22, 0.18, 0.45, 1),
    ("Rodrygo", "罗德里戈", "RW", 19, 82, 88, 78, 80, 88, 42, 70, 0.18, 0.16, 0.45, 0),
    ("Richarlison", "里沙利松", "ST", 9, 82, 84, 84, 76, 84, 45, 82, 0.24, 0.10, 0.5, 1),
    ("Gabriel Jesus", "加布里埃尔·热苏斯", "ST", 16, 83, 84, 84, 78, 86, 50, 78, 0.22, 0.10, 0.45, 0),
]

ENG_PLAYERS = [
    ("Jordan Pickford", "乔丹·皮克福德", "GK", 1, 84, 60, 25, 72, 50, 20, 75, 0.0, 0.0, 0.4, 1),
    ("Aaron Ramsdale", "亚伦·拉姆斯戴尔", "GK", 13, 82, 55, 22, 70, 50, 20, 76, 0.0, 0.0, 0.4, 0),
    ("John Stones", "约翰·斯通斯", "CB", 5, 84, 70, 50, 80, 70, 84, 80, 0.04, 0.03, 0.65, 1),
    ("Harry Maguire", "哈里·马奎尔", "CB", 6, 81, 60, 50, 72, 60, 84, 86, 0.05, 0.03, 0.7, 1),
    ("Kyle Walker", "凯尔·沃克", "RB", 2, 84, 92, 55, 75, 75, 80, 80, 0.04, 0.10, 0.55, 1),
    ("Luke Shaw", "卢克·肖", "LB", 3, 82, 82, 55, 78, 76, 78, 76, 0.04, 0.12, 0.55, 1),
    ("Kieran Trippier", "基兰·特里皮尔", "RB", 12, 82, 78, 60, 84, 76, 80, 72, 0.04, 0.16, 0.5, 0),
    ("Eric Dier", "埃里克·戴尔", "CB", 17, 79, 65, 50, 76, 65, 82, 84, 0.04, 0.03, 0.65, 0),
    ("Declan Rice", "德克兰·赖斯", "CDM", 4, 84, 76, 65, 80, 76, 84, 84, 0.06, 0.08, 0.7, 1),
    ("Jude Bellingham", "裘德·贝林厄姆", "CM", 22, 84, 78, 78, 82, 84, 76, 82, 0.10, 0.14, 0.55, 1),
    ("Jordan Henderson", "乔丹·亨德森", "CM", 8, 80, 70, 70, 80, 75, 76, 80, 0.06, 0.10, 0.6, 0),
    ("Mason Mount", "梅森·芒特", "CAM", 19, 82, 76, 76, 84, 84, 65, 70, 0.12, 0.16, 0.5, 1),
    ("Harry Kane", "哈里·凯恩", "ST", 9, 89, 70, 92, 84, 82, 45, 84, 0.32, 0.16, 0.45, 1),
    ("Bukayo Saka", "布卡约·萨卡", "RW", 17, 84, 84, 76, 82, 88, 60, 72, 0.16, 0.16, 0.45, 1),
    ("Phil Foden", "菲尔·福登", "LW", 20, 84, 84, 80, 86, 88, 50, 68, 0.18, 0.18, 0.45, 1),
    ("Marcus Rashford", "马库斯·拉什福德", "LW", 11, 84, 92, 84, 76, 86, 38, 75, 0.20, 0.12, 0.45, 0),
]

POR_PLAYERS = [
    ("Diogo Costa", "迪奥戈·科斯塔", "GK", 22, 82, 60, 25, 75, 52, 22, 78, 0.0, 0.0, 0.4, 1),
    ("Rui Patrício", "鲁伊·帕特里西奥", "GK", 1, 82, 55, 22, 65, 48, 20, 76, 0.0, 0.0, 0.4, 0),
    ("Rúben Dias", "鲁本·迪亚斯", "CB", 4, 88, 75, 55, 80, 70, 88, 86, 0.05, 0.03, 0.7, 1),
    ("Pepe", "佩佩", "CB", 3, 83, 65, 50, 75, 65, 86, 80, 0.04, 0.03, 0.85, 1),
    ("João Cancelo", "若昂·坎塞洛", "RB", 20, 87, 86, 70, 86, 86, 76, 76, 0.06, 0.18, 0.5, 1),
    ("Diogo Dalot", "迪奥戈·达洛特", "RB", 2, 80, 84, 60, 76, 80, 76, 76, 0.04, 0.10, 0.5, 0),
    ("Raphaël Guerreiro", "拉斐尔·格雷罗", "LB", 5, 82, 78, 70, 84, 84, 72, 70, 0.06, 0.16, 0.5, 1),
    ("Nuno Mendes", "努诺·门德斯", "LB", 19, 80, 88, 60, 76, 84, 76, 76, 0.04, 0.12, 0.55, 0),
    ("Bernardo Silva", "贝尔纳多·席尔瓦", "CM", 10, 88, 80, 78, 88, 90, 60, 65, 0.16, 0.22, 0.45, 1),
    ("Bruno Fernandes", "布鲁诺·费尔南德斯", "CAM", 8, 87, 76, 84, 90, 84, 60, 75, 0.18, 0.26, 0.55, 1),
    ("William Carvalho", "威廉·卡瓦略", "CDM", 14, 78, 65, 65, 75, 72, 78, 82, 0.05, 0.08, 0.7, 0),
    ("Otávio", "奥塔维奥", "CM", 25, 80, 75, 72, 80, 80, 70, 72, 0.06, 0.12, 0.55, 1),
    ("Cristiano Ronaldo", "克里斯蒂亚诺·罗纳尔多", "ST", 7, 89, 80, 92, 80, 84, 35, 78, 0.32, 0.10, 0.4, 1),
    ("João Félix", "若昂·费利克斯", "ST", 11, 82, 80, 76, 80, 86, 40, 65, 0.18, 0.16, 0.4, 0),
    ("Rafael Leão", "拉斐尔·莱昂", "LW", 17, 84, 90, 80, 75, 88, 38, 78, 0.22, 0.12, 0.45, 1),
    ("Diogo Jota", "迪奥戈·若塔", "LW", 21, 84, 86, 84, 78, 84, 50, 76, 0.22, 0.14, 0.5, 0),
]

CRO_PLAYERS = [
    ("Dominik Livaković", "多米尼克·利瓦科维奇", "GK", 1, 80, 60, 25, 68, 50, 20, 75, 0.0, 0.0, 0.4, 1),
    ("Ivica Ivušić", "伊维察·伊武希奇", "GK", 12, 74, 55, 22, 60, 45, 18, 72, 0.0, 0.0, 0.4, 0),
    ("Domagoj Vida", "多马戈伊·维达", "CB", 21, 78, 65, 45, 70, 60, 80, 80, 0.04, 0.03, 0.7, 1),
    ("Joško Gvardiol", "约什科·格瓦迪奥尔", "CB", 20, 84, 80, 50, 76, 72, 84, 84, 0.05, 0.04, 0.7, 1),
    ("Dejan Lovren", "德扬·洛夫伦", "CB", 6, 78, 60, 45, 72, 60, 80, 84, 0.04, 0.03, 0.75, 0),
    ("Borna Sosa", "博尔纳·索萨", "LB", 19, 78, 80, 55, 76, 76, 76, 76, 0.03, 0.10, 0.55, 1),
    ("Josip Juranović", "约西普·尤拉诺维奇", "RB", 22, 78, 80, 55, 76, 76, 76, 76, 0.03, 0.10, 0.55, 1),
    ("Borna Barišić", "博尔纳·巴里希奇", "LB", 3, 76, 75, 55, 75, 72, 74, 74, 0.03, 0.08, 0.55, 0),
    ("Luka Modrić", "卢卡·莫德里奇", "CM", 10, 87, 76, 76, 92, 86, 70, 65, 0.10, 0.20, 0.5, 1),
    ("Mateo Kovačić", "马特奥·科瓦契奇", "CM", 8, 84, 80, 70, 86, 86, 76, 78, 0.08, 0.14, 0.55, 1),
    ("Marcelo Brozović", "马尔切洛·布罗佐维奇", "CDM", 11, 84, 70, 70, 86, 80, 80, 80, 0.06, 0.12, 0.65, 1),
    ("Lovro Majer", "洛夫罗·马耶尔", "CAM", 7, 80, 76, 72, 84, 86, 60, 70, 0.10, 0.16, 0.5, 0),
    ("Andrej Kramarić", "安德列·克拉马里奇", "ST", 9, 82, 76, 84, 80, 82, 50, 76, 0.22, 0.14, 0.5, 1),
    ("Bruno Petković", "布鲁诺·佩特科维奇", "ST", 16, 76, 70, 80, 70, 76, 38, 84, 0.18, 0.08, 0.45, 0),
    ("Ivan Perišić", "伊万·佩里西奇", "LW", 4, 82, 80, 78, 80, 84, 60, 78, 0.16, 0.18, 0.5, 1),
    ("Mario Pašalić", "马里奥·帕萨利奇", "CAM", 15, 80, 75, 76, 80, 82, 65, 78, 0.12, 0.14, 0.55, 1),
]

ALL_TEAMS_2022 = {
    "ARG": ARG_PLAYERS,
    "FRA": FRA_PLAYERS,
    "BRA": BRA_PLAYERS,
    "ENG": ENG_PLAYERS,
    "POR": POR_PLAYERS,
    "CRO": CRO_PLAYERS,
}
