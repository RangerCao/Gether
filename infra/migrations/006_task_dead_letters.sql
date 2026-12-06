CREATE TABLE IF NOT EXISTS task_dead_letters (
    id          BIGSERIAL PRIMARY KEY,
    task_id     UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    code        TEXT NOT NULL,
    message     TEXT,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    replayed    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_task_dead_letters_task
    ON task_dead_letters (task_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_task_dead_letters_unreplayed
    ON task_dead_letters (created_at DESC) WHERE replayed = false;
