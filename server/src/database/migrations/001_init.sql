-- PLC VoiceLogic schema v1
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS projects (
  id                   TEXT PRIMARY KEY,
  project_name         TEXT NOT NULL,
  machine_name         TEXT NOT NULL DEFAULT '',
  description          TEXT NOT NULL DEFAULT '',
  plc_manufacturer     TEXT NOT NULL DEFAULT '',
  plc_model            TEXT NOT NULL DEFAULT '',
  plc_platform         TEXT NOT NULL DEFAULT 'IEC_61131_3',
  programming_standard TEXT NOT NULL DEFAULT 'IEC_61131_3',
  input_method         TEXT NOT NULL DEFAULT 'voice',
  original_instruction TEXT,
  transcription        TEXT,
  audio_file_path      TEXT,
  analysis_json        TEXT,
  ir_json              TEXT,
  st_code              TEXT,
  st_manual            INTEGER NOT NULL DEFAULT 0,
  st_hash              TEXT,
  project_status       TEXT NOT NULL DEFAULT 'draft',
  created_at           TEXT NOT NULL,
  updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  tag_name    TEXT NOT NULL,
  data_type   TEXT NOT NULL,
  direction   TEXT NOT NULL CHECK (direction IN ('INPUT','OUTPUT','INTERNAL')),
  address     TEXT,
  description TEXT,
  UNIQUE (project_id, tag_name)
);

CREATE TABLE IF NOT EXISTS programs (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  program_name TEXT NOT NULL,
  program_data TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rungs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  program_id  INTEGER NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
  rung_number INTEGER NOT NULL,
  rung_data   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS validation_results (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  severity     TEXT NOT NULL CHECK (severity IN ('error','warning','info')),
  error_code   TEXT NOT NULL,
  message      TEXT NOT NULL,
  related_rung INTEGER,
  related_tag  TEXT,
  recommendation TEXT,
  created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_versions (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id       TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  version_number   INTEGER NOT NULL,
  label            TEXT NOT NULL DEFAULT '',
  project_snapshot TEXT NOT NULL,
  created_at       TEXT NOT NULL,
  UNIQUE (project_id, version_number)
);

CREATE TABLE IF NOT EXISTS audio_files (
  id            TEXT PRIMARY KEY,
  project_id    TEXT REFERENCES projects(id) ON DELETE SET NULL,
  source        TEXT NOT NULL CHECK (source IN ('recording','upload')),
  original_name TEXT NOT NULL,
  stored_name   TEXT NOT NULL,
  mime          TEXT NOT NULL,
  size_bytes    INTEGER NOT NULL,
  duration_sec  REAL,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transcriptions (
  id           TEXT PRIMARY KEY,
  audio_id     TEXT NOT NULL REFERENCES audio_files(id) ON DELETE CASCADE,
  project_id   TEXT REFERENCES projects(id) ON DELETE SET NULL,
  status       TEXT NOT NULL CHECK (status IN ('processing','completed','failed')),
  stage        TEXT NOT NULL DEFAULT 'queued',
  progress     REAL NOT NULL DEFAULT 0,
  text         TEXT,
  words_json   TEXT,
  confidence   REAL,
  model        TEXT,
  error        TEXT,
  created_at   TEXT NOT NULL,
  completed_at TEXT
);

CREATE TABLE IF NOT EXISTS activity (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
  kind       TEXT NOT NULL,
  message    TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tags_project ON tags(project_id);
CREATE INDEX IF NOT EXISTS idx_versions_project ON project_versions(project_id);
CREATE INDEX IF NOT EXISTS idx_validation_project ON validation_results(project_id);
CREATE INDEX IF NOT EXISTS idx_activity_created ON activity(created_at);
