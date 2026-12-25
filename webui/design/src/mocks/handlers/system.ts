// Whether the machine is well.
import DEPENDENCIES from "../seeds/dependencies.json";
import DISKS from "../seeds/disks.json";
import DISKS_BLOCKED from "../seeds/disks-blocked.json";
import ERRORS from "../seeds/errors.json";
import INDEX_HEALTH from "../seeds/index-health.json";
import SCHEDULERS from "../seeds/schedulers.json";
import SERVICES from "../seeds/services.json";
import { GET, route } from "./shared";
import { mockState } from "../state";
import { trackersState } from "../trackers-state";
import { heldCauses, serviceDownSince } from "./posed-block";
import type { Schemas } from "../../lib/contract-schemas";
import type { MockRoute } from "../router";

// A POSED HEALTHY MACHINE answers the same facts, each state that asks for
// care turned to its healthy twin: a disk nearly full has room, the index's
// anomalies are none. The contract's own state codes.
const NEARLY_FULL: Schemas["DiskFact"]["state"] = "nearly_full";
const TO_CLEAN: Schemas["IndexFact"]["state"] = "to_clean";

/**
 * The disks as the layer answers them: the seed, or its posed healthy twin.
 *
 * THE TWIN'S FIGURE AGREES WITH ITS WORD (row 905): the line states the floor, so a disk posed with room is posed
 * with more free space than its floor, never « de la place » under it.
 *
 * @returns What the read answers at rest.
 */
function disksAsPosed(): Schemas["DiskFact"][] {
  const seeded = DISKS as Schemas["DiskFact"][];
  if (!mockState().machineHealthy) return seeded;
  return seeded.map((disk) => (disk.state === NEARLY_FULL
    ? { ...disk, state: "room", freeBytes: Math.max(disk.freeBytes ?? 0, 2 * disk.floorBytes) }
    : disk));
}

/**
 * The index's figures as the layer answers them: the seed, or its posed healthy twin.
 *
 * @returns What the read answers.
 */
function indexAsPosed(): Schemas["IndexFact"][] {
  const seeded = INDEX_HEALTH as Schemas["IndexFact"][];
  if (!mockState().machineHealthy) return seeded;
  return seeded.map((fact) =>
    fact.state === TO_CLEAN ? { ...fact, state: "none", count: 0, parts: null } : fact);
}

/**
 * A dependency as the layer answers it: down since when it was posed down.
 *
 * @param fact The seeded dependency.
 * @returns The fact, down with its `since` when a block posed it so.
 */
function downWhenPosed(fact: Schemas["DependencyFact"]): Schemas["DependencyFact"] {
  // A CLIENT THAT IS OFF (switched off or never configured) is served as the server serves it: no state, said disabled.
  if (fact.id === "qbittorrent" && trackersState().clientOff) {
    return { id: fact.id, state: "unknown", since: null, checkedAt: null, restriction: "disabled" };
  }
  const since = serviceDownSince(fact.id);
  return since === undefined ? fact : { ...fact, state: "offline", since };
}

// A library with no disk to receive a medium (maquette-blocked § 1.2).
const LIBRARY_FULL = "library_full";

// The staging disk's id, as the server serves it: no library disk, so never short of room for a full library.
const STAGING = "staging";

/**
 * The disks as a posed block leaves them — the door « Voir les disques » lands on
 * a section saying the cause the card said (maquette-blocked § 1.3), a fact
 * absent at rest:
 *
 * - the STAGING disk without room (`insufficient_space`), and the volume where
 *   qBittorrent downloaded unreadable (`content_missing`), each a row of its
 *   own, from `disks-blocked.json`;
 * - a library with no disk to receive the medium (`library_full`): every
 *   library disk short of room, none saying a free space a figure would
 *   contradict.
 *
 * A derivation, shown as one: the backend reads the disks' space (BK1, BK2).
 *
 * @param disks The disks as the layer answers them at rest.
 * @returns The disks, as the blocks posed now leave them.
 */
function disksUnderBlocks(disks: Schemas["DiskFact"][]): Schemas["DiskFact"][] {
  const causes = heldCauses();
  const library = causes.has(LIBRARY_FULL)
    ? disks.map((disk) => (disk.id === STAGING
      ? disk
      : { ...disk, state: NEARLY_FULL, freeBytes: null, totalBytes: null }))
    : disks;
  const named = DISKS_BLOCKED as Record<string, Schemas["DiskFact"]>;
  const posed = Object.keys(named).filter((cause) => causes.has(cause)).map((cause) => named[cause]);
  // A disk a block poses replaces its row at rest: the staging is served once, as the server serves it.
  return [...posed, ...library.filter((disk) => !posed.some((one) => one.id === disk.id))];
}

/** The scheduled jobs posed off, per state of the layer — renewed by a reset like the rest of its state. */
const jobsOff = new WeakMap<object, Set<string>>();

/**
 * Poses one scheduled job as switched off by its own switch, until the layer is next reset.
 *
 * A DERIVATION, never read: the server serves each job's switch (`SchedulerFact.enabled` and `offBy`), and the seed
 * holds the detection on. Posed so the « ⋮ » sheet of a detection that is off can be drawn (row 786 j).
 *
 * @param id The job, as the contract names it.
 */
export function poseSchedulerJobOff(id: string): void {
  const owner = mockState();
  jobsOff.set(owner, new Set([...(jobsOff.get(owner) ?? []), id]));
}

/**
 * The scheduled jobs as the layer answers them: the seed, a posed job answered as the server answers one that is off.
 *
 * @returns Every job, a posed one with no next pass and its own switch named.
 */
function schedulersAsPosed(): Schemas["SchedulerFact"][] {
  const seeded = SCHEDULERS as Schemas["SchedulerFact"][];
  const off = jobsOff.get(mockState());
  if (off === undefined) return seeded;
  return seeded.map((job) => (off.has(job.id) ? { ...job, enabled: false, nextAt: null, offBy: "job" } : job));
}

// What an answer carries when the maquette genuinely has nothing to put there.
const NOTHING_TO_REPORT = "";

/** Every route this subject answers. */
export function systemRoutes(): MockRoute[] {
  return [
    route("readServices", GET, "/system/services", () => SERVICES),
    route("readDependencies", GET, "/system/dependencies", () => (DEPENDENCIES as Schemas["DependencyFact"][]).map(downWhenPosed)),
    route("readErrors", GET, "/system/errors", () => ERRORS),
    route("readSchedulers", GET, "/maintenance/schedulers", schedulersAsPosed),
    route("readDisks", GET, "/maintenance/disks", () => disksUnderBlocks(disksAsPosed())),
    route("readIndexHealth", GET, "/maintenance/index-health", indexAsPosed),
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
