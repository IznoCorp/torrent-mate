// The actions, and what they cost.
import DELETION_JOURNAL from "../seeds/deletion-journal.json";
import MAINTENANCE_ACTIONS from "../seeds/maintenance-actions.json";
import { GET, POST, field, route } from "./shared";
import { recordMaintenanceRun } from "./maintenance-trial";
import { mockState } from "../state";
import { scenario } from "../scenario";
import { refused, type MockRoute } from "../router";
import type { components } from "../../contract/types";

type PipelineState = components["schemas"]["PipelineState"];

// Shared with the pipeline: an action asked for during a run is QUEUED and
// visibly so, never refused.
const RUNNING: PipelineState = "running";
const QUEUED: PipelineState = "queued";
const IDLE: PipelineState = "idle";

// The uid an ask names when its request settled before any worker opened its run.
const NEVER_RAN_UID = "maintenance-never-ran";

// The rows the server answers when no limit is asked.
const JOURNAL_PAGE = 50;

// Why an action nobody holds is refused, in the problem body's own words.
const UNKNOWN_ACTION = "no maintenance action carries that identifier";

// Why a writing action with no preview is refused when no mode is named, in the problem body's own words.
const NO_PREVIEW = "the action has no dry run: its real run must be asked";

/**
 * One page of the journal, newest first, its total the whole journal's.
 *
 * @param query The request's `limit` and `offset`.
 * @returns The page.
 */
function journalPage(query: URLSearchParams): components["schemas"]["DeletionJournal"] {
  const journal = DELETION_JOURNAL as components["schemas"]["DeletionJournal"];
  const offset = Number(query.get("offset") ?? 0);
  const limit = Number(query.get("limit") ?? JOURNAL_PAGE);
  return { total: journal.total, rows: journal.rows.slice(offset, offset + limit) };
}

/** Every route this subject answers. */
export function maintenanceRoutes(): MockRoute[] {
  return [
    route("readMaintenanceActions", GET, "/maintenance/actions", () => MAINTENANCE_ACTIONS),
    route(
      "runMaintenanceAction",
      POST,
      "/maintenance/actions/{actionId}/run",
      (request) => {
        const held = mockState();
        const known = MAINTENANCE_ACTIONS.find(
          (action) => action.id === request.parameters.actionId,
        );
        if (known === undefined) return refused(404, UNKNOWN_ACTION, "maintenance.action_unknown");
        // THE ANSWER IS ALWAYS « queued », as the server's: an ask is queued and
        // never started in the request. A DRY run changes nothing, including the
        // machine's state: that is the whole of what a blank run means.
        // A MODE NOBODY NAMED IS THE PREVIEW, as the server's: an empty body never obtains a real run. A
        // read-only action has nothing to preview and writes nothing, so it runs; a writing one with no
        // preview is refused until its real run is asked.
        const asked = field(request.body, "dryRun");
        // A CHECK RUN ALONE is a blank run of the verification, and opens no real run: nothing is recorded.
        if (field(request.body, "check") !== undefined) return { state: QUEUED, uid: null };
        if (typeof asked !== "boolean" && !known.dryRun && known.risk !== "ro") {
          return refused(400, NO_PREVIEW, "request.invalid");
        }
        if (typeof asked === "boolean" ? asked : known.dryRun) {
          // WHAT A DELETING COMMAND'S TRIAL NAMED is recorded: it opens the real run.
          return { state: QUEUED, uid: known.risk === "destructive" ? recordMaintenanceRun(known.id, true) : null };
        }
        // A REQUEST THAT NEVER BECAME A RUN: the ask names a uid the history will never hold (row 536 D19).
        if (held.maintenanceLeavesNoRun) return { state: QUEUED, uid: NEVER_RAN_UID };
        // THE LOCK IS THE COMMAND'S when it starts at once; queued behind a run, it is not yet.
        if (held.pipelineState === IDLE) {
          held.maintenanceCommand = known.id;
          held.pipelineSince = scenario().now;
        }
        held.pipelineState = held.pipelineState === IDLE ? RUNNING : QUEUED;
        // THE RUN'S OWN IDENTIFIER, never the last run's: answering the previous one's uid made a
        // maintenance action claim the pipeline's last run as its own. The mock records the run settled at
        // once, so the panel has an outcome to say (row 536 D19).
        return { state: QUEUED, uid: recordMaintenanceRun(known.id, false) };
      },
    ),
    route("readDeletionJournal", GET, "/maintenance/destructive-log", (request) => journalPage(request.query)),
  ];
}
