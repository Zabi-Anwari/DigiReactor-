-- One run is one database of the model service. A fresh replay starts a new run.
CREATE TABLE IF NOT EXISTS readings (
    run_id  bigint           NOT NULL,
    sensor  text             NOT NULL,
    time    timestamp        NOT NULL,  -- plant time
    value   double precision NOT NULL,
    source  text             NOT NULL,
    PRIMARY KEY (run_id, sensor, time)
);

-- What the operator decided, with the exact advice that was on the screen.
CREATE TABLE IF NOT EXISTS decisions (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id          bigint      NOT NULL,
    advice_id       uuid        NOT NULL UNIQUE,
    decided_at      timestamptz NOT NULL DEFAULT now(),
    issue_day       date        NOT NULL,
    action          text        NOT NULL CHECK (action IN ('accepted', 'rejected')),
    feed_change_pct double precision NOT NULL,
    safety_level    text        NOT NULL,
    note            text        NOT NULL DEFAULT '',
    advice          jsonb       NOT NULL
);
-- Added later, so that databases made before still work.
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS automatic boolean NOT NULL DEFAULT false;
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS answer text;  -- what the plant said to the feed order
CREATE INDEX IF NOT EXISTS decisions_by_run ON decisions (run_id, id DESC);

CREATE TABLE IF NOT EXISTS settings (
    name  text  PRIMARY KEY,
    value jsonb NOT NULL
);
