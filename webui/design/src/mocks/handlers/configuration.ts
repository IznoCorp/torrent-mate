// The settings and the secrets.
import { GET, POST, PUT, route } from "./shared";
import { mockState } from "../state";
import { refused, type MockRoute } from "../router";
import { configurationFiles, contentDigest, writeFileContent } from "../configuration-files";
import { activationRefusal } from "./trackers";
import { stopRunningCrossSeeds } from "./cross-seed";

// Why a file's read is refused: the layer holds no content under that name.
const UNKNOWN_FILE = "no configuration file carries that name";

/** The settings each search and grab reads for itself: saved, they are in force at the next pass. */
const READ_BY_EACH_PASS: ReadonlySet<string> = new Set([
  "acquire.max_episode_size_gb", "acquire.max_film_size_gb", "acquire.max_season_size_gb", "acquire.freeleech_only_trackers",
  "acquire.prefer_low_ratio_cost", "acquire.min_resolution", "acquire.accepted_sources", "acquire.accepted_codecs",
  "acquire.preferred_source", "acquire.preferred_codec",
  // RWK's settings are read whole at each pass (`app/configuration/switches.py`).
  "rwk.mode", "rwk.trackers.c411.enabled", "rwk.trackers.v3x.enabled", "rwk.trackers.draupnirr.enabled",
]);

/** The metadata sources' settings: their order, and whether each runs. */
const PROVIDER_KEYS = ["providers.", "metadata.priorities."];

/**
 * Whether a setting saved is in force without a restart.
 *
 * @param key The setting's dotted key.
 * @returns True for what the server reads again.
 */
function readAgain(key: string): boolean {
  return READ_BY_EACH_PASS.has(key) || PROVIDER_KEYS.some((prefix) => key.startsWith(prefix));
}

// The master and the local override: no overlay, so no save writes them.
const NOT_SAVED = new Set(["config", "local"]);

/**
 * A file's name without its extension, as the settings name it.
 *
 * @param name The name asked.
 * @returns The stem.
 */
function stem(name: string): string {
  return name.replace(/\.json5$/, "");
}

/**
 * The digest of one file's settings as the layer holds them now.
 *
 * @param file The file.
 * @returns Its digest.
 */
function settingsDigest(file: string): string {
  return contentDigest(mockState().settings.flatMap((topic) => topic.settings)
    .filter((setting) => setting.file === file)
    .map((setting) => [setting.key, setting.raw]));
}

/**
 * Puts one edit under its dotted key, a copy of the content left as it was.
 *
 * @param values The file's content.
 * @param key The dotted key.
 * @param value What it takes.
 * @returns The content with that key written.
 */
function placed(values: Record<string, unknown>, key: string, value: unknown): Record<string, unknown> {
  const [head, ...rest] = key.split(".");
  const below = values[head];
  return {
    ...values,
    [head]: rest.length === 0
      ? value
      : placed(typeof below === "object" && below !== null ? below as Record<string, unknown> : {}, rest.join("."), value),
  };
}

/** Every route this subject answers. */
export function configurationRoutes(): MockRoute[] {
  return [
    route("readSettings", GET, "/config/schema", () => mockState().settings.map((topic) => ({
      ...topic, files: topic.fileNames.map((name) => ({ name, digest: settingsDigest(name) })),
    }))),
    // A secret's VALUE is never read back. The seed carries which keys exist
    // and whether each is defined, and that is the whole of what this answers.
    route("readSecrets", GET, "/config/secrets", () => mockState().secrets),
    route("updateSecrets", PUT, "/config/secrets", (request) => {
      const held = mockState();
      const asked = Object.entries((request.body ?? {}) as Record<string, unknown>);
      // A NAME THE INSTANCE DOES NOT OFFER writes nothing, and is never echoed back.
      if (asked.some(([key]) => !held.secrets.some((secret) => secret.key === key))) {
        return refused(422, "No secret of that name is set here.", "secret.unknown");
      }
      for (const [key, value] of asked) {
        // An EMPTY value clears a secret. Marking a key defined because it
        // was mentioned would make clearing one look like setting it.
        held.secrets.find((secret) => secret.key === key)!.defined = value !== "";
      }
      held.restartRequired = true;
      return { restartRequired: held.restartRequired };
    }),
    // ONE FILE'S CONTENT, as the layer holds it — what an editor opens on.
    route("readConfigurationFile", GET, "/config/files/{name}", (request) =>
      configurationFiles().find((file) => file.name === request.parameters.name)
        ?? refused(404, UNKNOWN_FILE)),
    // Derived from the seeded settings, whose topics name their own files.
    route("readConfigurationFiles", GET, "/config/files", () => {
      const held = mockState();
      const names = new Set<string>();
      for (const topic of held.settings) {
        for (const name of topic.fileNames) names.add(name);
      }
      return [...names].map((name) => ({
        name,
        changed: held.changedFiles.includes(name),
      }));
    }),
    // A write is RECORDED, or the next read contradicts it: save a file, list
    // the files, and nothing had changed.
    //
    // AND THE VALUE IS KEPT, which is B-342. This handler recorded the file's
    // NAME and never read the request's BODY, so the next `readSettings`
    // answered the seed: the operator saved, was told « Enregistré », and
    // watched the row go back to what it had been. A layer that answers
    // without moving certifies nothing (D7), and an interface that says a
    // thing was done when it was not is NE-DOIT-PAS-1 — the two halves of one
    // defect, and this is the half that lives here.
    route("updateConfigurationFile", PUT, "/config/files/{name}", (request) => {
      const held = mockState();
      const name = request.parameters.name;
      const file = stem(name);
      const content = configurationFiles().find((one) => stem(one.name) === file);
      const settings = held.settings.flatMap((topic) => topic.settings).filter((setting) => setting.file === file);
      if (NOT_SAVED.has(file) || (content === undefined && settings.length === 0)) {
        return refused(404, UNKNOWN_FILE, "configuration.file_unknown");
      }
      const body = (request.body ?? {}) as { edits?: Record<string, unknown>; digest?: string };
      const edits = body.edits ?? {};
      // A TRACKER STILL FAILING IS NOT SWITCHED BACK ON: the write is refused
      // whole, by code, and nothing lands (demand T2).
      const failing = activationRefusal(edits);
      if (failing !== null) {
        return refused(422, "This tracker still fails: it is not switched on.", "tracker.still_failing", failing);
      }
      // A FILE THAT MOVED TAKES NOTHING. « Rien n'a été écrit » is what the
      // conflict banner says, so a layer that recorded the values anyway would
      // make the banner a lie one level down.
      //
      // THREE WAYS A FILE MOVES. The digest it was read at no longer names it;
      // `conflict` is a DIAL, raised by a rule that then reads what it raised;
      // `movedFiles` is a property of the FILE, seeded, so a HAND with no dial
      // reaches B-299's banner simply by saving a setting that lives in it.
      // THE MOCK STOPS EVERY RUNNING PAIR: none is kept seeding, so both counts read zero.
      const keptSeeding = { owed: 0, unknown: 0 };
      const conflict = { restartRequired: held.restartRequired, conflict: true, crossSeedsKeptSeeding: keptSeeding };
      if (held.conflict || held.movedFiles.includes(file)) return conflict;
      if (content !== undefined && settings.length === 0) {
        // A WHOLE VALUE under a key of the file's own content, as the ranking editor writes.
        const written = Object.entries(edits).reduce((values, [key, value]) => placed(values, key, value), content.values);
        if (!writeFileContent(content.name, written, body.digest ?? "")) return conflict;
      } else {
        if (body.digest !== settingsDigest(file)) return conflict;
        const unknown = Object.keys(edits).filter((key) => !settings.some((setting) => setting.key === key));
        if (unknown.length > 0) {
          return refused(422, "The configuration would not load with these values.", "configuration.invalid",
            { keys: unknown, codes: unknown.map(() => "unknown_key") });
        }
        // THE VALUE IS KEPT (B-342): a write that only recorded the file's name
        // left the next read answering the seed.
        for (const setting of settings) {
          if (setting.key in edits) setting.raw = edits[setting.key];
        }
      }
      if (!held.changedFiles.includes(file)) held.changedFiles = [...held.changedFiles, file];
      // « COUPER AUSSI LES CROSS-SEEDS EN COURS » (round 9 Q5): the running pairs
      // stop in the SAME call the switch is written by, never a second one.
      if (request.query.get("stopRunningCrossSeeds") === "true") stopRunningCrossSeeds(edits);
      // OWED FOR WHAT A RUNNING PROCESS HOLDS: a search loads its own limits as it starts, and a metadata source's
      // order is taken while the process runs, as the server says it.
      if (!Object.keys(edits).every(readAgain)) held.restartRequired = true;
      return { restartRequired: held.restartRequired, conflict: false, crossSeedsKeptSeeding: keptSeeding };
    }),
    // NOTHING RUNS IN THE PROTOTYPE'S QUEUE: the question then says so.
    route("readRestartEffects", GET, "/config/restart-web", () => ({ running: [] })),
    route("restartWeb", POST, "/config/restart-web", () => {
      const held = mockState();
      held.restartRequired = false;
      held.changedFiles = [];
      return { ok: true };
    }),
    route("readConfigurationStatus", GET, "/config/status", () => {
      const held = mockState();
      return { restartRequired: held.restartRequired, processes: held.restartRequired ? ["supervisor", "web"] : [],
        files: held.restartRequired ? [...held.changedFiles] : [], restartAvailable: true };
    }),
  ];
}
