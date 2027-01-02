-- 070: the follow rules are gone (the operator, 2027-01-01).
--
-- A rule matched a provider's list (a studio, a director, an actor, a saga, a title's words) and asked for what it
-- found. Its three tables go, the two that point at it first. WHAT A RULE ASKED FOR STAYS: an ordinary follow, its
-- requester the account the rule belonged to, as `acquisition_requester` says; only which rule asked is forgotten.
-- `sqlite_sequence` loses the line of `follow_rule` with its table.

BEGIN TRANSACTION;

DROP TABLE follow_rule_request;
DROP TABLE follow_rule_match;
DROP TABLE follow_rule;

INSERT OR IGNORE INTO schema_version(version) VALUES (70);
PRAGMA user_version = 70;

COMMIT;
