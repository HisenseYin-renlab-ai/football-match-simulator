-- Football Match Simulator schema v1
-- See DESIGN.md §数据库 Schema

CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  name_zh TEXT,
  country_code TEXT UNIQUE,
  type TEXT DEFAULT 'national',
  primary_color TEXT,
  secondary_color TEXT,
  logo_url TEXT,
  elo_rating REAL,
  attack REAL,
  defense REAL,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS players (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name TEXT NOT NULL,
  name_zh TEXT,
  team_id INTEGER REFERENCES teams(id),
  position TEXT,
  jersey_number INTEGER,
  height_cm INTEGER,
  photo_url TEXT,
  overall INTEGER,
  pace INTEGER,
  shooting INTEGER,
  passing INTEGER,
  dribbling INTEGER,
  defending INTEGER,
  physical INTEGER,
  xg_share REAL DEFAULT 0,
  assist_share REAL DEFAULT 0,
  aggression REAL DEFAULT 0.5,
  is_starter INTEGER DEFAULT 0,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(team_id, full_name)
);

CREATE TABLE IF NOT EXISTS coaches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT,
  name_zh TEXT,
  team_id INTEGER REFERENCES teams(id) UNIQUE,
  preferred_formation TEXT,
  avg_sub_minutes TEXT,
  style_tags TEXT
);

CREATE TABLE IF NOT EXISTS matches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date DATE,
  home_team_id INTEGER,
  away_team_id INTEGER,
  home_score INTEGER,
  away_score INTEGER,
  competition TEXT,
  events_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_players_team ON players(team_id);
CREATE INDEX IF NOT EXISTS idx_matches_date ON matches(date);
