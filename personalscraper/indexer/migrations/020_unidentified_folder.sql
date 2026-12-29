-- 020: the library folders a scan saw and could not index.
--
-- A folder with no sheet, or whose sheet bears no provider id, gets no ``media_item`` row: a row of the
-- index has a provider id. It was therefore on no screen, and nothing offered to say what it is. What the
-- scan saw is kept here, beside the index's rows and never among them, until the folder is identified or gone.

BEGIN TRANSACTION;

CREATE TABLE unidentified_folder (
    folder_key TEXT PRIMARY KEY,           -- item_repo.dispatch_path_key(path): one row for every spelling
    path       TEXT NOT NULL,              -- the folder, as the disk spells it
    disk       TEXT NOT NULL,              -- the configured id of its disk
    kind       TEXT NOT NULL CHECK (kind IN ('movie', 'show')),
    title      TEXT NOT NULL,              -- its name, the year left out
    reason     TEXT NOT NULL,              -- why it has no id (_item_stage.idless_reason)
    seen_at    INTEGER NOT NULL            -- the last scan that saw it so, epoch seconds
) WITHOUT ROWID;

INSERT INTO schema_version (version) VALUES (20);
PRAGMA user_version = 20;

COMMIT;
