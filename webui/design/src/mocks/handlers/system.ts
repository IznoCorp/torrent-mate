// Whether the machine is well.
import DEPENDENCIES from "../seeds/dependencies.json";
import DISKS from "../seeds/disks.json";
import ERRORS from "../seeds/errors.json";
import INDEX_HEALTH from "../seeds/index-health.json";
import SCHEDULERS from "../seeds/schedulers.json";
import SERVICES from "../seeds/services.json";
import { GET, route } from "./shared";
import { trackersState } from "../trackers-state";
import type { Schemas } from "../../lib/contract-schemas";
import type { MockRoute } from "../router";

/**
 * A dependency as the layer answers it.
 *
 * @param fact The seeded dependency.
 * @returns The fact as seeded; a client that is off, as the server serves it.
 */
function servedFact(fact: Schemas["DependencyFact"]): Schemas["DependencyFact"] {
  // A CLIENT THAT IS OFF (switched off or never configured) is served as the server serves it: no state, said disabled.
  if (fact.id === "qbittorrent" && trackersState().clientOff) {
    return { id: fact.id, state: "unknown", since: null, checkedAt: null, restriction: "disabled" };
  }
  return fact;
}

// What an answer carries when the maquette genuinely has nothing to put there.
const NOTHING_TO_REPORT = "";

/** Every route this subject answers. */
export function systemRoutes(): MockRoute[] {
  return [
    route("readServices", GET, "/system/services", () => SERVICES),
    route("readDependencies", GET, "/system/dependencies", () => (DEPENDENCIES as Schemas["DependencyFact"][]).map(servedFact)),
    route("readErrors", GET, "/system/errors", () => ERRORS),
    route("readSchedulers", GET, "/maintenance/schedulers", () => SCHEDULERS),
    route("readDisks", GET, "/maintenance/disks", () => DISKS),
    route("readIndexHealth", GET, "/maintenance/index-health", () => INDEX_HEALTH),
    // No build of its own either: the commit is empty, as `readVersion`'s is below.
    route("readHealth", GET, "/health", () => ({ status: "ok", buildCommit: NOTHING_TO_REPORT })),
    // The maquette is not a server and has no version of its own. The shape is
    // answered so a surface can be wired to it; the value is EMPTY rather than
    // invented, because a plausible-looking version string is exactly the kind
    // of made-up datum this whole lot exists to keep out. The operation's
    // `x-unseeded` in the contract says so.
    route("readVersion", GET, "/version", () => ({
      version: NOTHING_TO_REPORT,
      commit: NOTHING_TO_REPORT,
    })),
  ];
}
