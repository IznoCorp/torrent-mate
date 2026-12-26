// The settings screen's own working state, and the three small answers read
// off it.
//
// It is INTERFACE state, never server state: which rubric is open, what the
// search says, the edits not yet saved, and the two banners the screen raises
// itself. The page and the panels READ it and the verbs WRITE it in place; the
// store's version bump is what makes a component read it again.
import type { Setting, SettingsState } from "./types";

/** The one settings working state. Mutated in place; never replaced. */
export const SETTINGS_STATE: SettingsState = {
  modifs: new Map(),
  topic: null,
  q: "",
  conflict: false,
  conflictFiles: [],
  digests: new Map(),
  refused: new Map(),
  sent: new Map(),
  saving: null,
  adding: null,
};

// HOW A FILE IS NAMED is `lib/setting-files`'s answer: other features name one too.
export { fileName } from "../../lib/setting-files";

/**
 * A file's name without its extension, as the catalogue names it.
 *
 * @param name The file's name.
 * @returns The stem.
 */
export function fileStem(name: string): string {
  return name.replace(/\.json5$/, "");
}

/**
 * The files the pending edits would write, each once.
 *
 * @returns The files, in the order their first edit was made.
 */
export function changedFiles(): string[] {
  return [...new Set([...SETTINGS_STATE.modifs.keys()].map((identifier) => identifier.split(":")[0]))];
}

/**
 * What a field's text BECOMES, in the type the setting came from.
 *
 * A number field hands back a string; stored as one it would compare unequal to
 * the file's number for ever, so it goes back as a number — or as the file's
 * own value when the text is not one, and as nothing when it is empty.
 *
 * @param setting The setting edited.
 * @param text What the field holds.
 * @returns The value to store, or null for an emptied field.
 */
export function typedValue(setting: Setting, text: string): unknown {
  if (setting.type === "number") {
    const number = Number(text);
    return text.trim() === "" ? null : Number.isNaN(number) ? setting.raw : number;
  }
  return text === "" ? null : text;
}

// One cron field as the scheduler's arithmetic reads it: `*`, a number or a range, an optional step, in a list.
const CRON_FIELD = /^(\*|\d+(-\d+)?)(\/\d+)?(,(\*|\d+(-\d+)?)(\/\d+)?)*$/;

/**
 * Why a typed text is not a value this setting can hold.
 *
 * A SCHEDULE IS FIVE CRON FIELDS. The server refuses anything else when the file is saved, which was the first
 * moment the reader learned it: the text had been filed as pending and echoed as typed. It is refused where it
 * is typed, and nothing is filed for it. An emptied field is not refused: it asks the value removed.
 *
 * @param setting The setting edited.
 * @param text What the field holds.
 * @returns The catalogue key of the sentence that says why, or null when the text is a value.
 */
export function refusedText(setting: Setting, text: string): string | null {
  if (setting.type !== "schedule" || text.trim() === "") return null;
  const fields = text.trim().split(/\s+/);
  return fields.length === 5 && fields.every((field) => CRON_FIELD.test(field)) ? null : "settings.field.scheduleRefused";
}
