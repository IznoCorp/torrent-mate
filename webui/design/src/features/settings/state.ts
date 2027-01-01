// The settings screen's own working state, and the three small answers read
// off it.
//
// It is INTERFACE state, never server state: which rubric is open, what the
// search says, the edits not yet saved, and the two banners the screen raises
// itself. The page and the panels READ it and the verbs WRITE it in place; the
// store's version bump is what makes a component read it again.
import { writeRefusalWords } from "../../lib/refusal";
import { scheduleFault, settingInWords, validDuration } from "../../lib/setting-words";
import i18next from "i18next";
import type { Setting, SettingsState } from "./types";

/** The one settings working state. Mutated in place; never replaced. */
export const SETTINGS_STATE: SettingsState = {
  modifs: new Map(),
  topic: null,
  q: "",
  conflict: false,
  conflictFiles: [],
  digests: new Map(),
  bases: new Map(),
  refused: new Map(),
  sent: new Map(),
  saving: null,
  restarting: false,
  writingSecrets: new Map(),
  adding: null,
  rowsTaken: 0,
  draft: null,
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
  // AN EMPTY TEXT THE FILE HOLDS stays that text: written as nothing it would read as a change, and be refused.
  return text === "" && setting.raw !== "" ? null : text;
}

/** Why a typed text is refused: the catalogue key of the sentence, and what it names. */
export type TextRefusal = { key: string; values?: Record<string, string> };

/**
 * The refusal of an entry that reads as no number: « 15- », « 1e », « 15.. ».
 *
 * EMPTYING THE FIELD IS ADVISED ONLY WHERE IT IS TAKEN: followed on a setting that must hold a value, the advice was
 * refused in turn.
 *
 * @param setting The setting edited.
 * @returns The refusal.
 */
export function unreadableNumber(setting: Setting): TextRefusal {
  return { key: setting.required === true ? "settings.field.numberUnreadableRequired" : "settings.field.numberUnreadable" };
}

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
 * Why a typed schedule is refused: the fault the scheduler would find, worded.
 *
 * @param text What the field holds.
 * @returns The refusal, or null when the schedule is taken.
 */
function scheduleRefusal(text: string): TextRefusal | null {
  const fault = scheduleFault(text);
  if (fault === null) return null;
  if (fault.kind === "shape") return { key: "settings.field.scheduleRefused" };
  if (fault.kind === "never") return { key: "settings.field.scheduleNever" };
  // THE FIELD OUT OF ITS RANGE IS NAMED: « 61 25 * * * » has its five fields, and was told it had not.
  return {
    key: "settings.field.scheduleFieldOut",
    values: {
      field: i18next.t(`settings.field.scheduleFields.${fault.index}`),
      typed: fault.typed,
      low: String(fault.low),
      high: String(fault.high),
    },
  };
}

/**
 * Why a typed number is refused: outside the bounds the catalogue serves, or a decimal where a whole number is held.
 *
 * @param setting The setting edited.
 * @param number The number typed.
 * @returns The refusal, or null when the number is taken.
 */
function numberRefusal(setting: Setting, number: number): TextRefusal | null {
  if (setting.integer === true && !Number.isInteger(number)) return { key: "settings.field.numberWhole" };
  if (setting.minimum !== undefined && number < setting.minimum)
    return { key: "settings.field.numberBelow", values: { minimum: boundSaid(setting.minimum) } };
  if (setting.exclusiveMinimum !== undefined && number <= setting.exclusiveMinimum)
    return { key: "settings.field.numberNotAbove", values: { minimum: boundSaid(setting.exclusiveMinimum) } };
  if (setting.maximum !== undefined && number > setting.maximum)
    return { key: "settings.field.numberAbove", values: { maximum: boundSaid(setting.maximum) } };
  if (setting.exclusiveMaximum !== undefined && number >= setting.exclusiveMaximum)
    return { key: "settings.field.numberNotBelow", values: { maximum: boundSaid(setting.exclusiveMaximum) } };
  return null;
}

/**
 * Why a typed text is not a value this setting can hold, with what the sentence names.
 *
 * REFUSED WHERE IT IS TYPED, WITH THE SERVER'S OWN RULES. The server refuses a bad value when the file is saved,
 * which was the first moment the reader learned it: the text had been filed as pending and echoed as typed. A
 * schedule is five cron fields, each in its range, on a date that comes; a number stays inside the bounds the
 * catalogue serves for it, strict ones included (none served, none checked), and is whole where its field is; a
 * duration is a whole number and one unit; a path the catalogue says absolute starts at the root. An emptied
 * field asks the value removed, and is refused where the catalogue says the setting takes none (`required`) —
 * unless the file holds that empty text itself, which is then no change.
 *
 * @param setting The setting edited.
 * @param text What the field holds.
 * @returns The refusal, or null when the text is a value.
 */
export function refusalOf(setting: Setting, text: string): TextRefusal | null {
  if (text.trim() === "") return setting.required === true && setting.raw !== text ? { key: "settings.field.required" } : null;
  if (setting.type === "schedule") return scheduleRefusal(text);
  if (setting.type === "duration") return validDuration(text) ? null : { key: "settings.field.durationRefused" };
  // THE SERVER READS « ~ » AS A FOLDER'S NAME, never as the home: it is a relative path too.
  if (setting.type === "path") return setting.absolute === true && !text.trim().startsWith("/") ? { key: "settings.field.pathRelative" } : null;
  // A VALUE THE CATALOGUE CLOSES takes no other; the one the file holds already is no change.
  if (setting.type === "text" && setting.choices !== undefined && text !== setting.raw && !setting.choices.includes(text)) {
    return { key: "settings.field.notAnOption", values: { value: text, choices: setting.choices.join(", ") } };
  }
  if (setting.type !== "number") return null;
  const number = Number(text);
  return Number.isFinite(number) ? numberRefusal(setting, number) : unreadableNumber(setting);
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

/**
 * Why the last save did not take a setting.
 *
 * @param identifier The setting's `<file>:<key>`.
 * @returns The sentence, or null when nothing refused it.
 */
export function savedRefusal(identifier: string): string | null {
  const refusal = SETTINGS_STATE.refused.get(identifier);
  return refusal === undefined ? null : writeRefusalWords(refusal) ?? i18next.t("refusals.internal");
}
