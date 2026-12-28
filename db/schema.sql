-- 两端 · 后端设计 v3 · PostgreSQL 16+
-- 来源：两端-后端设计-v3.pdf 第 4.3 节。可直接执行：psql -d liangduan -f schema.sql
-- v3：无用户表，人用环境变量里的管理员钥匙；权限两档（read/write）；无认领字段；过程证据由 agent 自报。
-- 枚举用 CHECK 约束；events 只追加；actor_kind/actor_id 为多态操作者，无数据库级外键。


CREATE TABLE projects (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL UNIQUE,
  description text NOT NULL DEFAULT '',
  repo_url    text,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  next_number int  NOT NULL DEFAULT 1,         -- 工作项编号发号器
  created_at  timestamptz NOT NULL DEFAULT now(),
  archived_at timestamptz
);

CREATE TABLE docs (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES projects(id),
  title      text NOT NULL,
  kind       text NOT NULL CHECK (kind IN
               ('overview','config','api','contract','convention','decision','experiment')),
  body       text NOT NULL DEFAULT '',          -- Markdown
  repo_path  text,                              -- 仓库里也有的内容只指路径
  actor_kind text NOT NULL CHECK (actor_kind IN ('human','agent')),
  actor_id   uuid,                              -- human 时为空，agent 时指向 agents
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, title)
);

CREATE TABLE agents (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL UNIQUE,             -- claude-code / codex
  note        text NOT NULL DEFAULT '',
  created_at  timestamptz NOT NULL DEFAULT now(),
  disabled_at timestamptz
);

CREATE TABLE tokens (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id     uuid NOT NULL REFERENCES agents(id),
  name         text NOT NULL,                   -- 本机 Claude Code · 主开发
  token_hash   text NOT NULL UNIQUE,            -- sha256(原文)
  prefix       text NOT NULL,                   -- 原文前 8 位，列表里用来辨认
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz,
  revoked_at   timestamptz
);

CREATE TABLE token_grants (
  token_id   uuid NOT NULL REFERENCES tokens(id),
  project_id uuid NOT NULL REFERENCES projects(id),
  permission text NOT NULL CHECK (permission IN ('read','write')),
  PRIMARY KEY (token_id, project_id)
);

CREATE TABLE work_items (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id   uuid NOT NULL REFERENCES projects(id),
  number       int  NOT NULL,
  type         text NOT NULL DEFAULT 'feature' CHECK (type IN ('bug','feature','chore')),
  status       text NOT NULL DEFAULT 'confirm'
                 CHECK (status IN ('confirm','running','review','accepted','cancelled')),
  raw_input    jsonb NOT NULL DEFAULT '{}',     -- {text, material_ids}
  phenomenon   text NOT NULL DEFAULT '',        -- 现象
  expectation  text NOT NULL DEFAULT '',        -- 期望
  dont_touch   text NOT NULL DEFAULT '',        -- 不要碰；打回原因追加在这里
  actor_kind   text NOT NULL CHECK (actor_kind IN ('human','agent')),
  actor_id     uuid,                            -- 创建者：human 时为空
  blocked_at   timestamptz,                     -- 有未回答的提问时非空
  reject_count int  NOT NULL DEFAULT 0,
  version      int  NOT NULL DEFAULT 1,
  confirmed_at timestamptz,
  submitted_at timestamptz,                     -- 进入 review
  accepted_at  timestamptz,
  cancelled_at timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, number)
);
CREATE INDEX work_items_open ON work_items(project_id, status) WHERE status <> 'cancelled';

CREATE TABLE tasks (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  work_item_id uuid NOT NULL REFERENCES work_items(id),
  seq          int  NOT NULL,
  title        text NOT NULL,
  state        text NOT NULL DEFAULT 'todo' CHECK (state IN ('todo','doing','done','failed')),
  note         text,
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (work_item_id, seq)
);

CREATE TABLE questions (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  work_item_id uuid NOT NULL REFERENCES work_items(id),
  asked_by     uuid NOT NULL REFERENCES agents(id),
  kind         text NOT NULL CHECK (kind IN ('confirm','info')),
  body         text NOT NULL,
  options      jsonb,                           -- 可选：[{"label":"...","value":"..."}]
  answer       text,
  answered_at  timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE evidence (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  work_item_id uuid NOT NULL REFERENCES work_items(id),
  layer        text NOT NULL CHECK (layer IN ('process','result')),
  seq          bigserial,                     -- 同一批里的显示顺序
  name         text NOT NULL,                   -- 测试 14/14、Lint（agent 自报）
  status       text NOT NULL CHECK (status IN ('pass','fail','running','skipped')),
  detail       text,
  actor_kind   text NOT NULL CHECK (actor_kind IN ('agent')),
  actor_id     uuid NOT NULL REFERENCES agents(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX evidence_item ON evidence(work_item_id, layer);

CREATE TABLE materials (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id   uuid NOT NULL REFERENCES projects(id),
  work_item_id uuid REFERENCES work_items(id),
  doc_id       uuid REFERENCES docs(id),
  kind         text NOT NULL CHECK (kind IN ('image','video','log','file')),
  filename     text NOT NULL,
  mime         text NOT NULL,
  size         int  NOT NULL,
  storage_path text NOT NULL,                   -- data/materials/<uuid>
  actor_kind   text NOT NULL CHECK (actor_kind IN ('human','agent')),
  actor_id     uuid,                            -- human 时为空
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE rules (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  scope              text NOT NULL DEFAULT 'global' CHECK (scope IN ('global')),
  body               text NOT NULL,
  source_question_id uuid REFERENCES questions(id),  -- 从哪次无意义的 yes 沉淀
  enabled            boolean NOT NULL DEFAULT true,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE events (
  id           bigserial PRIMARY KEY,           -- 单调游标
  project_id   uuid REFERENCES projects(id),
  work_item_id uuid,
  type         text NOT NULL,
  actor_kind   text NOT NULL CHECK (actor_kind IN ('human','agent','system')),
  actor_id     uuid,
  at           timestamptz NOT NULL DEFAULT now(),
  payload      jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX events_project ON events(project_id, id);
CREATE INDEX events_item    ON events(work_item_id, id);
