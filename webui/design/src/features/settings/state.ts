// The settings screen's own working state, and the three small answers read
// off it.
//
// It is INTERFACE state, never server state: which rubric is open, what the
// search says, the edits not yet saved, and the two banners the screen raises
// itself. The page and the panels READ it and the verbs WRITE it in place; the
// store's version bump is what makes a component read it again.
import { settingInWords, validDuration, validSchedule } from "../../lib/setting-words";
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

/** Why a typed text is refused: the catalogue key of the sentence, and what it names. */
export type TextRefusal = { key: string; values?: Record<string, string> };

/**
 * A number as a refusal names it: written as the setting writes its own value.
 *
 * @param bound The bound.
 * @returns The bound, in the interface's language.
 */
function boundSaid(bound: number): string {
  return settingInWords("number", bound);
}

/**
 * Why a typed text is not a value this setting can hold, with what the sentence names.
 *
 * REFUSED WHERE IT IS TYPED, WITH THE SERVER'S OWN BOUNDS. The server refuses a bad value when the file is saved,
 * which was the first moment the reader learned it: the text had been filed as pending and echoed as typed. A
 * schedule is five cron fields, each in its range; a number stays inside the bounds the catalogue serves for it
 * (none served, none checked); a duration is a whole number and one unit. An emptied field is not refused: it asks
 * the value removed.
 *
 * @param setting The setting edited.
 * @param text What the field holds.
 * @returns The refusal, or null when the text is a value.
 */
export function refusalOf(setting: Setting, text: string): TextRefusal | null {
  if (text.trim() === "") return null;
  if (setting.type === "schedule") return validSchedule(text) ? null : { key: "settings.field.scheduleRefused" };
  if (setting.type === "duration") return validDuration(text) ? null : { key: "settings.field.durationRefused" };
  if (setting.type !== "number") return null;
  const number = Number(text);
  if (Number.isNaN(number)) return null;
  if (setting.minimum !== undefined && number < setting.minimum)
    return { key: "settings.field.numberBelow", values: { minimum: boundSaid(setting.minimum) } };
  if (setting.maximum !== undefined && number > setting.maximum)
    return { key: "settings.field.numberAbove", values: { maximum: boundSaid(setting.maximum) } };
  return null;
}

/**
 * The catalogue key of the sentence that refuses a typed text.
 *
 * @param setting The setting edited.
 * @param text What the field holds.
 * @returns The key, or null when the text is a value.
 */
export function refusedText(setting: Setting, text: string): string | null {
  return refusalOf(setting, text)?.key ?? null;
}
