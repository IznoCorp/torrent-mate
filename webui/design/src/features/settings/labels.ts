// design/src/features/settings/labels.ts
// HOW A SETTING IS NAMED — the one implementation, for both the page that
// lists the settings and the panel that edits one.
//
// There were two: the fragment's (`libelleReglage` / `sujetReglage` /
// `uniteDe`, over four literal tables) and the panel component's copy of it.
// Two implementations of the same naming is one defect waiting: a label
// curated on one side and not the other renames a row on the page and leaves
// the panel above it saying something else. The tables live in `fr.json`
// (`settings.labels` / `subjects` / `units`) and this module is what reads
// them, so the page, the panel and the fragment's own panel title all name a
// setting the same way, by construction. They are read in the INTERFACE's
// language, French when the resources are not loaded.
//
// THE DICTIONARIES ARE READ FROM THE RESOURCE DIRECTLY, not through `t()`:
// these are plain functions, not components, so they cannot hold a hook; their
// keys are DATA (setting ids, path segments, unit suffixes) rather than
// translation keys; and a key absent from a table has a fallback of its own
// that `t()`'s missing-key behaviour would fight.
//
// THE DETECTOR IS PART OF THE NAMING, not a diagnostic beside it. A path
// segment nobody named falls through to its humanised machine word — a tracker
// added tomorrow shows up as a raw key — and the only way to see that from
// outside is to record it as it happens. The set is published for the rule
// that reads it (R60), and the rule's own POSITIVE CONTROL exists because a
// hold asserting an empty set is also satisfied by a detector that stopped
// recording: the wave that moved this code out of the fragment had first to
// bring the recording with it, or the hold would have gone green on nothing.
import i18next from "i18next";
import fr from "../../i18n/fr.json";
import { type Setting } from "../../features/settings/types";
import { savedFile } from "../../lib/setting-files";
import { scheduleInWords, settingInWords } from "../../lib/setting-words";

/**
 * One of the settings' tables, in the interface's language.
 *
 * Their keys are DATA: unit suffixes (`units`), a leaf name or a full path
 * (`labels`, `notes`), a path segment (`subjects`) — never translation keys.
 *
 * @param table Which table.
 * @returns It, the French one when the resources are not loaded.
 */
function words(table: "labels" | "notes" | "subjects" | "units" | "emptied" | "withoutValue"): Record<string, string> {
  const held = i18next.getResource?.(i18next.resolvedLanguage ?? i18next.language, "translation", `settings.${table}`);
  return (held as Record<string, string> | undefined) ?? fr.settings[table];
}

// A leaf key alone does not identify a setting. `enabled` sits under every
// tracker, every torrent client, every metadata provider and the web server —
// the row is labelled by its SUBJECT (the instance it belongs to), then by
// what it does. Segments naming a COLLECTION rather than an instance carry
// nothing and are dropped.
const SETTING_CONTAINERS = new Set([
  "providers",
  "clients",
  "categories",
  "priorities",
  "defaults",
  "genre_mapping",
  "cadence",
  "jobs",
]);

// A SCHEDULED JOB is named as the system page names it, never by its id.
const JOB_PREFIX = "schedules.jobs.";

// Every segment that fell through to its machine word, recorded as it
// happens. It catches an ABSENT name, never a wrong one — a wrong one is only
// caught by reading the file the segment comes from.
const unnamedSubjects = new Set<string>();

// AN ENTRY MAY CARRY DOTS OF ITS OWN: a tracker is keyed by its domain
// (`tracker.providers.v3x.club.cross_seed`), so splitting on every dot reads
// « v3x » and « club » as two subjects. Under these collections the entry
// runs from the collection to the FIRST of its own fields — `TrackerProviderConfig`'s
// — and is one segment, whatever dots it holds.
const ENTRY_OWN_FIELDS: Readonly<Record<string, ReadonlySet<string>>> = {
  "tracker.providers": new Set(["enabled", "economy", "cross_seed", "accepts_uploads"]),
};

/**
 * A setting's key cut into its path segments, an entry keyed by a domain kept whole.
 *
 * @param key The setting's key.
 * @returns The segments, the leaf included.
 */
function keySegments(key: string): string[] {
  for (const [collection, fields] of Object.entries(ENTRY_OWN_FIELDS)) {
    if (!key.startsWith(`${collection}.`)) continue;
    const rest = key.slice(collection.length + 1).split(".");
    const own = rest.findIndex((segment, index) => index > 0 && fields.has(segment));
    if (own <= 0) break;
    return [...collection.split("."), rest.slice(0, own).join("."), ...rest.slice(own)];
  }
  return key.split(".");
}

export function settingSubject(setting: Setting): string {
  if (setting.key.startsWith(JOB_PREFIX)) {
    const job = setting.key.slice(JOB_PREFIX.length).split(".")[0];
    return i18next.t(`screens.system.job.${job}`, { defaultValue: job });
  }
  // The SUBJECT names, keyed by the path segment they name: a segment absent
  // from the table falls back to itself, underscores spaced out.
  const names = words("subjects");
  // A SETTING THE LOCAL OVERRIDE HOLDS KEEPS ITS HOME FILE'S PATH: its leading segment names that file, one of
  // its rubric's, and is no more a subject there than under the file itself (« torrent · qBittorrent » read the
  // file's name as a subject on an environment whose `local.json5` holds the client).
  const homes = savedFile(setting.file) ? [] : (setting.topic?.fileNames as readonly string[] | undefined) ?? [];
  const segments = keySegments(setting.key)
    .slice(0, -1)
    .filter((s, index) => s !== setting.file && !(index === 0 && homes.includes(s)) && !SETTING_CONTAINERS.has(s));
  return segments
    .map((s) => {
      // A DOMAIN NAMES ITSELF: it is the tracker's name as the Trackers page reads it.
      if (s.includes(".")) return names[s] ?? s;
      if (!names[s]) unnamedSubjects.add(s);
      return names[s] ?? s.replace(/_/g, " ");
    })
    .join(" · ");
}

export function settingLabel(setting: Setting): string {
  // A full path wins over a leaf: `language` means the metadata language in
  // one file and the scrape language in another, and two rows reading
  // « Langue des métadonnées » would name the same thing twice.
  const labels = words("labels");
  const name = nameOf(setting.key);
  const genre = i18next.getResource?.(i18next.resolvedLanguage ?? i18next.language, "translation", "settings.genre");
  const clean =
    labels[setting.key] ??
    labels[name] ??
    (/^\d+$/.test(name)
      ? `${(genre as string | undefined) ?? fr.settings.genre} ${name}`
      : name.replace(/_/g, " "));
  const subject = settingSubject(setting);
  return subject ? `${subject} — ${clean}` : clean;
}

/**
 * The unit a setting's figure is counted in.
 *
 * A FULL KEY WINS OVER A SUFFIX, as a label does: `timeout_per_tracker` and `circuit_breaker_cooldown` are seconds
 * and their name does not say so.
 *
 * @param setting The setting.
 * @returns The unit's word, or null when the setting has none.
 */
export function unitOf(setting: Setting): string | null {
  const units = words("units");
  const last = nameOf(setting.key).split("_").pop();
  return units[setting.key] ?? (last ? (units[last] ?? null) : null);
}

/**
 * A setting's value as its ROW says it: the figure with its unit.
 *
 * THE UNIT STOOD ONLY BESIDE THE PANEL'S FIELD: « 720 » on the row of a session's life said no unit. A number that
 * holds a figure says it with its measure; « ratio » is no measure (« 1,0 ratio »), and a value not set has none.
 *
 * @param setting The setting.
 * @param value The value the row shows: the pending edit, or the file's.
 * @param said That value in the interface's words.
 * @returns What the row prints.
 */
export function saidWithUnit(setting: Setting, value: unknown, said: string): string {
  const unit = unitOf(setting);
  if (setting.type !== "number" || typeof value !== "number" || unit === null || unit === words("units").ratio) return said;
  return `${said} ${unit}`;
}

/**
 * The table that words a setting's closed values, by its key.
 *
 * @param key The setting's key.
 * @returns The table's name under `settings.structure.values`, or null for a value that has no word.
 */
function valueTable(key: string): string | null {
  // A CATEGORY READ BY ITS IDENTIFIER (« movies_animation ») where the disks' panel says « Films d'animation »
  // (preprod reading, 2026-12-27): one thing, one name.
  if (key.startsWith("genre_mapping.") || key === "anime_rule.maps_to") return "categories";
  return nameOf(key) === "applies_to" ? "applies_to" : null;
}

/**
 * One value a setting takes, in the interface's word for it.
 *
 * @param key The setting's key.
 * @param value The value as the file writes it.
 * @returns Its word, or the value when nobody worded it.
 */
export function valueWord(key: string, value: unknown): unknown {
  const table = typeof value === "string" ? valueTable(key) : null;
  return table === null ? value : i18next.t(`settings.structure.values.${table}.${value as string}`, { defaultValue: value as string });
}

/**
 * What a setting holds, in the interface's words: one writer for its row, the search and its panel.
 *
 * AN EMPTIED SCHEDULE IS NOT « NO SCHEDULE »: the job follows its default, which is said, « non défini » read as a
 * job that would run no more (preprod reading, 2026-12-27).
 *
 * @param setting The setting.
 * @param value The value to say: the pending edit, or the file's.
 * @param whole Whether a list names every member.
 * @returns The words.
 */
export function settingSaid(setting: Setting, value: unknown, whole = false): string {
  if (setting.type === "schedule" && setting.fallback !== undefined && (value === null || value === undefined || value === "")) {
    return i18next.t("settingValue.defaultScheduleNamed", { words: scheduleInWords(setting.fallback) });
  }
  // A SETTING EMPTIED ON PURPOSE says what that does: « aucune valeur » read as a threshold nobody had set, over an
  // alert that was switched off.
  const none = value === null ? entryWords(words("withoutValue"), setting.key) : undefined;
  return none ?? settingInWords(setting.type, valueWord(setting.key, value), setting.precision, whole);
}

/**
 * A setting's short name: its key's last segment.
 *
 * @param key The setting's key.
 * @returns The leaf.
 */
function nameOf(key: string): string {
  const segments = keySegments(key);
  return segments[segments.length - 1];
}

// The tables whose entries share one note: the entry's name is written `*`.
const NOTE_ENTRIES = ["tracker.providers.", "categories.", "torrent.clients."];

/**
 * The sentence a setting is explained with, when it has one.
 *
 * @param key The setting's key.
 * @returns The note, or undefined.
 */
export function settingNote(key: string): string | undefined {
  return entryWords(words("notes"), key);
}

/**
 * What emptying a setting does, for one whose emptiness has an effect of its own.
 *
 * @param key The setting's key.
 * @returns The sentence, or undefined for a setting that simply holds nothing then.
 */
export function emptiedNote(key: string): string | undefined {
  return entryWords(words("emptied"), key);
}

/**
 * What a table of sentences says of a setting: by its full key, else by the entry of the table it belongs to.
 *
 * @param notes The table, keyed by dotted key, `*` standing for an entry's name.
 * @param key The setting's key.
 * @returns The sentence, or undefined.
 */
export function entryWords(notes: Record<string, string>, key: string): string | undefined {
  if (notes[key] !== undefined) return notes[key];
  const segments = keySegments(key);
  // A GENRE TABLE'S ENTRIES say what their table says.
  if (segments[0] === "genre_mapping") return notes[segments.slice(0, 2).join(".")];
  const table = NOTE_ENTRIES.find((prefix) => key.startsWith(prefix));
  if (table === undefined) return undefined;
  const depth = table.split(".").length - 1;
  return notes[[...segments.slice(0, depth), "*", ...segments.slice(depth + 1)].join(".")];
}

declare global {
  interface Window {
    // The seam the settings panel's title and the rule that reads the
    // detector both go through. The module that owns the naming exports it,
    // and the harness publishes it for the rule.
    __settingLabels: {
      label: (setting: Setting) => string;
      subject: (setting: Setting) => string;
      unit: (setting: Setting) => string | null;
      unnamedSubjects: Set<string>;
    };
  }
}

export const settingLabels = {
  label: settingLabel,
  subject: settingSubject,
  unit: unitOf,
  unnamedSubjects,
};
