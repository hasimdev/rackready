PRAGMA user_version = 2;  -- raise this when a table changes, so an old database file is noticed

-- RackReady tables. Dates are ISO text (YYYY-MM-DD). The check uses IS, because = gives NULL for a
-- malformed date and SQLite lets a NULL check pass.

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

-- Who supplies what -------------------------------------------------------

CREATE TABLE suppliers (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    email_domain TEXT NOT NULL UNIQUE
) STRICT;

CREATE TABLE parts (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    unit      TEXT NOT NULL,
    move_days INTEGER NOT NULL CHECK (move_days >= 0),   -- transit between our own sites
    move_cost INTEGER NOT NULL CHECK (move_cost >= 0)    -- flat cost per move, in dollars
) STRICT;

-- What we are building ----------------------------------------------------

CREATE TABLE clusters (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    gpus_per_pod INTEGER NOT NULL CHECK (gpus_per_pod > 0),
    jira_epic    TEXT
) STRICT;

CREATE TABLE pods (
    cluster_id  TEXT NOT NULL REFERENCES clusters (id),
    number      INTEGER NOT NULL CHECK (number >= 1),
    target_date TEXT NOT NULL CHECK (date(target_date) IS target_date),
    PRIMARY KEY (cluster_id, number)
) STRICT;

CREATE TABLE cluster_parts (
    cluster_id  TEXT NOT NULL REFERENCES clusters (id),
    part_id     TEXT NOT NULL REFERENCES parts (id),
    qty_per_pod INTEGER NOT NULL CHECK (qty_per_pod >= 0),
    qty_shared  INTEGER NOT NULL CHECK (qty_shared >= 0),  -- needed before the first pod
    PRIMARY KEY (cluster_id, part_id)
) STRICT;

CREATE TABLE install_steps (
    step INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    days INTEGER NOT NULL CHECK (days >= 0)
) STRICT;

CREATE TABLE milestones (
    id          TEXT PRIMARY KEY,
    cluster_id  TEXT NOT NULL REFERENCES clusters (id),
    kind        TEXT NOT NULL CHECK (kind IN ('handover', 'power')),
    name        TEXT NOT NULL,
    supplier_id TEXT NOT NULL REFERENCES suppliers (id),
    due_date    TEXT NOT NULL CHECK (date(due_date) IS due_date),
    done        INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    UNIQUE (id, cluster_id)
) STRICT;

CREATE TABLE milestone_pods (
    milestone_id TEXT NOT NULL,
    cluster_id   TEXT NOT NULL,
    pod_number   INTEGER NOT NULL,
    PRIMARY KEY (milestone_id, pod_number),
    FOREIGN KEY (milestone_id, cluster_id) REFERENCES milestones (id, cluster_id),
    FOREIGN KEY (cluster_id, pod_number) REFERENCES pods (cluster_id, number)
) STRICT;

-- What we have and what is coming ----------------------------------------

CREATE TABLE stock (
    cluster_id      TEXT NOT NULL REFERENCES clusters (id),
    part_id         TEXT NOT NULL REFERENCES parts (id),
    qty             INTEGER NOT NULL CHECK (qty >= 0),
    reserved_qty    INTEGER NOT NULL DEFAULT 0,           -- may not be moved to another site
    reserved_reason TEXT,
    PRIMARY KEY (cluster_id, part_id),
    CHECK (reserved_qty BETWEEN 0 AND qty),
    CHECK (reserved_qty = 0 OR reserved_reason IS NOT NULL)
) STRICT;

CREATE TABLE order_lines (
    id            TEXT PRIMARY KEY,
    po_number     TEXT,                                   -- empty for moves between our sites
    supplier_id   TEXT REFERENCES suppliers (id),
    part_id       TEXT NOT NULL REFERENCES parts (id),
    cluster_id    TEXT NOT NULL REFERENCES clusters (id),
    qty           INTEGER NOT NULL CHECK (qty > 0),
    original_date TEXT NOT NULL CHECK (date(original_date) IS original_date),  -- never changes
    promised_date TEXT NOT NULL CHECK (date(promised_date) IS promised_date),  -- latest agreed
    expedite_days INTEGER CHECK (expedite_days > 0),
    expedite_cost INTEGER CHECK (expedite_cost >= 0),
    CHECK ((po_number IS NULL) = (supplier_id IS NULL)),
    CHECK ((expedite_days IS NULL) = (expedite_cost IS NULL))
) STRICT;

CREATE INDEX order_lines_by_po ON order_lines (po_number);

-- Supplier emails and the changes they ask for ----------------------------

CREATE TABLE emails (
    id         INTEGER PRIMARY KEY,
    message_id TEXT NOT NULL UNIQUE,                      -- a repeated email is stored once
    sender     TEXT NOT NULL,
    sent_date  TEXT NOT NULL CHECK (date(sent_date) IS sent_date),
    subject    TEXT NOT NULL,
    body       TEXT NOT NULL
) STRICT;

CREATE TABLE changes (
    id            INTEGER PRIMARY KEY,
    email_id      INTEGER NOT NULL REFERENCES emails (id),
    po_number     TEXT,                                   -- as written in the email
    qty           INTEGER CHECK (qty > 0),                -- empty means the whole order
    stated_date   TEXT CHECK (date(stated_date) IS stated_date),
    shift_amount  INTEGER,                                -- 3 in "three weeks late", negative if earlier
    shift_unit    TEXT CHECK (shift_unit IN ('days', 'business_days', 'weeks', 'months')),
    counted_from  TEXT CHECK (counted_from IN ('promised_date', 'email_date', 'unclear')),
    quote         TEXT NOT NULL,
    proposed_date TEXT CHECK (date(proposed_date) IS proposed_date),  -- worked out by code
    date_options  TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(date_options)),  -- for a person to pick from
    problems      TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(problems)),
    status        TEXT NOT NULL DEFAULT 'needs_review'
                  CHECK (status IN ('needs_review', 'ready', 'blocked', 'approved', 'rejected')),
    decided_by    TEXT,
    decided_at    TEXT,
    effect        TEXT CHECK (json_valid(effect)),        -- what approving it did to go-live dates
    CHECK ((shift_amount IS NULL) = (shift_unit IS NULL)),
    CHECK ((shift_amount IS NULL) = (counted_from IS NULL)),
    CHECK (status NOT IN ('ready', 'approved') OR proposed_date IS NOT NULL),
    CHECK (status NOT IN ('approved', 'rejected') OR decided_by IS NOT NULL)
) STRICT;

CREATE TABLE tickets (
    change_id INTEGER PRIMARY KEY REFERENCES changes (id), -- one ticket per change, at most
    label     TEXT NOT NULL UNIQUE,                        -- put on the Jira ticket, so we can find it again
    status    TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'created', 'failed')),
    attempts  INTEGER NOT NULL DEFAULT 0,
    next_try  REAL NOT NULL DEFAULT 0,                     -- seconds since 1970. A failed ticket is tried again.
    jira_key  TEXT,
    last_error TEXT,
    CHECK (status <> 'created' OR jira_key IS NOT NULL)
) STRICT;

-- A change leaves "ready" once. Approved, rejected and blocked are final.
CREATE TRIGGER changes_decided_once BEFORE UPDATE OF status ON changes
WHEN OLD.status IN ('approved', 'rejected', 'blocked') OR (NEW.status = 'approved' AND OLD.status <> 'ready')
BEGIN SELECT RAISE(ABORT, 'this change cannot move to that status'); END;

CREATE TRIGGER original_date_is_fixed BEFORE UPDATE OF original_date ON order_lines
BEGIN SELECT RAISE(ABORT, 'the original date never changes'); END;

-- What is on Slack. The worker posts or updates a message when its content no longer matches.
CREATE TABLE slack_cards (
    change_id INTEGER PRIMARY KEY REFERENCES changes (id),
    channel   TEXT NOT NULL,
    ts        TEXT NOT NULL,
    shown     TEXT NOT NULL
) STRICT;

-- Messages to the TPM about a cluster that became later. Saved with the approval, then sent.
CREATE TABLE notices (
    change_id INTEGER PRIMARY KEY REFERENCES changes (id),
    sent_at   TEXT
) STRICT;

-- Everything that happened, in order ---------------------------------------

CREATE TABLE history (
    id      INTEGER PRIMARY KEY,
    at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    details TEXT NOT NULL CHECK (json_valid(details))
) STRICT;

CREATE TRIGGER history_no_update BEFORE UPDATE ON history
BEGIN SELECT RAISE(ABORT, 'history cannot be edited'); END;
CREATE TRIGGER history_no_delete BEFORE DELETE ON history
BEGIN SELECT RAISE(ABORT, 'history cannot be deleted'); END;
