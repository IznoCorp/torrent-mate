// The save of the pending edits, and the rules it keeps.
//
// ONE SAVE IN FLIGHT: a second press joins the one under way. A file whose write
// the outbox holds is sent again only with an edit that write does not carry: the
// two become one write, the last value of each setting kept.
// ONLY WHAT WAS SENT AND WRITTEN LEAVES the pending edits: a value retyped since
// waits for the next save. THE VERSION AN EDIT IS PINNED ON is renewed only by a
// write this interface made over that same version (`renewPins`), so another
// operator's write still conflicts. A HELD WRITE IS NOT SAVED: its edits wait,
// and its departure says what became of it. A REFUSAL NAMES THE SETTINGS the
// engine refused and keeps the others.
//
// IT WRITES EACH CHANGED FILE over the digest it was read at, and reads what
// comes back (B-299). A conflict does not clear that file's edits: it moved under
// the editor, and throwing the operator's work away on top of that would be the
// second loss. What the other files took is written, and leaves the edits.
import i18next from "i18next";
import { editsWritten } from "../../lib/pending-edits-door";
import {
  HELD, heldBecause, heldWrites, isRequestFailure, onReplayed, rebaseHeld, sendHeld, sharedQueryClient,
  type Replayed, type RequestFailure,
} from "../../lib/query-client";
import { sayInTurn } from "../../lib/asked-outcomes";
import { failureWords, writeRefusalWords } from "../../lib/refusal";
import { redraw, toast } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { heldSaveFollowed } from "./held-save";
import { settingLabel } from "./labels";
import { sameValue } from "./pending-edits";
import {
  configurationStatusQuery, digestOnServer, heldDigest, heldSettings, renewPins, settingsQuery, writeConfigurationFile,
} from "./queries";
import { SETTINGS_STATE, changedFiles, fileName, fileStem } from "./state";
import type { SentWrite } from "./types";

// The status a write the engine REFUSES is answered with: a value it will not take.
const REFUSED = 422;

// The refusal that names a tracker rather than a key.
const STILL_FAILING = "tracker.still_failing";

// The address one file is written at.
const FILE_ADDRESS = "/api/v1/config/files/";

/**
 * A write's edits, as its body carries them.
 *
 * @param file The file.
 * @param write What was sent.
 * @returns Each dotted key and its value.
 */
function editsOf(file: string, write: SentWrite): Record<string, unknown> {
  return Object.fromEntries([...write.values].map(([identifier, value]) => [identifier.slice(file.length + 1), value]));
}

/**
 * Takes out of the pending edits what a write put in the file.
 *
 * @param write What was sent and written.
 */
function leave(write: SentWrite): void {
  for (const [identifier, value] of write.values) {
    SETTINGS_STATE.refused.delete(identifier);
    if (sameValue(SETTINGS_STATE.modifs.get(identifier), value)) SETTINGS_STATE.modifs.delete(identifier);
    // A VALUE RETYPED SINCE is now an edit over the one just written: this interface's, never another writer's.
    else SETTINGS_STATE.bases.set(identifier, value);
  }
}

/**
 * Whether a key the engine refused is about a setting a write carried: the key
 * itself, one inside its value, or a section that holds it.
 *
 * @param refused The key the refusal names.
 * @param key The setting's key.
 * @returns True when it is.
 */
function names(refused: string, key: string): boolean {
  return refused === key || refused.startsWith(`${key}.`) || key.startsWith(`${refused}.`);
}

/**
 * The key a refusal without `params.keys` is about, when it says one: the key
 * itself, or the switch of the tracker it names.
 *
 * @param failure What the write earned.
 * @returns The key, or undefined.
 */
function keyRefused({ code, params }: RequestFailure): string | undefined {
  if (typeof params?.key === "string") return params.key;
  return code === STILL_FAILING && typeof params?.tracker === "string"
    ? `tracker.providers.${params.tracker}.enabled`
    : undefined;
}

/**
 * Keeps a failed write where it is drawn, until the setting is written again.
 *
 * A REFUSAL (422) is the engine's answer: what it names will not happen, so
 * those edits are dropped and the others asked again (`writeTaken`). One that names none of them — the
 * configuration as a whole — is kept under the file's own `<file>:`, and drops
 * nothing; so is one that says nothing of which key it is about. Any other failure
 * decided nothing about the values: the edits stay, to be saved again.
 *
 * @param file The file.
 * @param write What was sent.
 * @param failure What the write earned.
 * @returns The settings the refusal names; none when it is not about the values, or names none of them.
 */
function refuse(file: string, write: SentWrite, failure: RequestFailure): ReadonlySet<string> {
  const keys = failure.params?.keys;
  const codes = failure.params?.codes;
  const about = new Set<string>();
  const refused = (identifier: string, params = failure.params) => {
    if (failure.status === REFUSED && write.values.has(identifier)) about.add(identifier);
    SETTINGS_STATE.refused.set(identifier, {
      status: failure.status, detail: failure.detail, code: failure.code, params,
    });
  };
  // A value retyped since is not the one the engine judged.
  const drop = (identifier: string) => {
    if (failure.status === REFUSED && sameValue(SETTINGS_STATE.modifs.get(identifier), write.values.get(identifier))) {
      SETTINGS_STATE.modifs.delete(identifier);
    }
  };
  if (!Array.isArray(keys) || !Array.isArray(codes)) {
    const key = keyRefused(failure);
    const named = key === undefined ? []
      : [...write.values.keys()].filter((identifier) => names(key, identifier.slice(file.length + 1)));
    if (named.length === 0 && failure.status === REFUSED) {
      refused(`${file}:`);
      return about;
    }
    for (const identifier of named.length === 0 ? write.values.keys() : named) {
      refused(identifier);
      drop(identifier);
    }
    return about;
  }
  oneByOne(failure).forEach((one, index) => {
    const key = String(keys[index]);
    const named = [...write.values.keys()].filter((identifier) => names(key, identifier.slice(file.length + 1)));
    const params = named.length === 0 ? { ...one.params, keys: [""] } : one.params;
    if (named.length === 0) refused(`${file}:`, params);
    for (const identifier of named) {
      refused(identifier, params);
      drop(identifier);
    }
  });
  return about;
}

/** How a save names a file it speaks of. */
type Named = (file: string) => string;

/** Asks again for what a write may have moved. */
async function readAgain(): Promise<void> {
  // WHAT IS ON DISK IS ASKED FOR AGAIN (B-342), after a conflict too: the rows
  // then show what the file holds now beside the edit kept.
  //
  // AND THE RESTART IS THE LAYER'S FACT (B-343): the banner reads the status.
  await sharedQueryClient?.invalidateQueries({ queryKey: settingsQuery.queryKey });
  await sharedQueryClient?.invalidateQueries({ queryKey: configurationStatusQuery.queryKey });
  // AND WHAT A SETTING GOVERNS ELSEWHERE re-reads it: a tracker's threshold
  // moves its alert in the render that follows, whichever door saved it.
  void editsWritten();
  redraw();
}

/**
 * The words naming some files, if any.
 *
 * @param key The sentence.
 * @param files The files.
 * @param named How a file is named.
 * @returns The sentence, or nothing.
 */
function saidOf(key: string, files: string[], named: Named = fileName): string[] {
  return files.length === 0 ? [] : [i18next.t(key, { files: files.map(named).join(", ") })];
}

/**
 * The words of what a save left waiting: the network is gone, or the server answered an error to what was kept.
 *
 * « HORS CONNEXION » IS SAID OF A NETWORK, never of a server that answers (played on dev, 2026-12-26: the sentence
 * stood beside a green dot).
 *
 * @param waiting The files whose write the outbox keeps.
 * @param named How a file is named.
 * @returns The sentence, or nothing.
 */
function waitingWords(waiting: string[], named: Named): string[] {
  const reason = failureWords(heldBecause());
  if (reason === undefined || waiting.length === 0) return saidOf("panels.setting.heldToast", waiting, named);
  return [i18next.t("panels.setting.keptByServerToast", { files: waiting.map(named).join(", "), reason })];
}

/**
 * Names what a failed write was about: the settings the engine refused, by their labels, before their file.
 *
 * « Non enregistré — trailers.json5 » named no setting, among fifty of one file (played on dev, 2026-12-26).
 *
 * @param file The file.
 * @param failure What its write earned.
 * @returns The settings and their file; the file alone when the refusal names none it holds.
 */
function refusedIn(file: string, failure: RequestFailure): string {
  return settingsIn(file, Array.isArray(failure.params?.keys) ? failure.params.keys.map(String) : [keyRefused(failure) ?? ""]);
}

/**
 * Names some settings of a file by their labels, before the file.
 *
 * @param file The file.
 * @param said Their dotted keys, or keys inside their values.
 * @returns The settings and their file; the file alone when the catalogue read here holds none of them.
 */
function settingsIn(file: string, said: string[]): string {
  const named = heldSettings().filter((setting) => fileStem(setting.file) === file
    && said.some((key) => key === setting.key || key.startsWith(`${setting.key}.`)));
  return named.length === 0 ? fileName(file)
    : i18next.t("panels.setting.namedIn", { settings: named.map(settingLabel).join(", "), file: fileName(file) });
}

/** One file's write that failed, and what it earned. */
type FileFailure = readonly [string, RequestFailure];

/**
 * Splits a refusal that names several settings: each has its own reason.
 *
 * @param failure What a write earned.
 * @returns One refusal per setting it names, with that setting's reason; the failure itself when it lists none.
 */
function oneByOne(failure: RequestFailure): RequestFailure[] {
  const { keys, codes, limits } = failure.params ?? {};
  if (!Array.isArray(keys) || !Array.isArray(codes) || keys.length === 0) return [failure];
  return keys.map((key, index) => ({ ...failure, params: {
    keys: [key], codes: [codes[index]], ...(Array.isArray(limits) ? { limits: [limits[index] ?? ""] } : {}),
  } }));
}

/**
 * The words of the writes that failed, one sentence per reason, each naming its settings' files.
 *
 * SAID WHERE THE PERSON IS: the page's own notice stands at its top, thousands of pixels above a save bar tapped
 * from the middle of it, and the button simply came back to « Enregistrer » (played on dev, 2026-12-26).
 *
 * @param failures Each file, and what its write earned.
 * @param named How a refused write is named.
 * @returns The sentences.
 */
function failedWords(
  failures: readonly FileFailure[], named: (file: string, failure: RequestFailure) => string = refusedIn,
): string[] {
  const byReason = new Map<string, string[]>();
  for (const [file, failure] of failures.flatMap(([file, whole]) => oneByOne(whole).map((one) => [file, one] as const))) {
    const reason = writeRefusalWords(failure) ?? i18next.t("refusals.internal");
    byReason.set(reason, [...(byReason.get(reason) ?? []), named(file, failure)]);
  }
  return [...byReason].map(([reason, files]) => i18next.t("panels.setting.notSavedToast", { files: files.join(", "), reason }));
}

/**
 * What is said of the files written: their names, and that a restart is owed when the answer says so.
 *
 * @param written The files.
 * @param restart Whether a write answered that a restart is owed.
 * @param named How a file is named.
 * @returns The sentences.
 */
function savedWords(written: string[], restart: boolean, named: Named = fileName): string[] {
  const saved = saidOf("panels.setting.savedToast", written, named);
  return saved.length > 0 && restart ? [...saved, i18next.t("panels.setting.restartToast")] : saved;
}

/**
 * Writes the edits of one file, and once more without those the engine will not take.
 *
 * ONE VALUE REFUSED HELD BACK THE OTHERS: the engine writes a file whole or not at all, so nine settings waited on the
 * tenth, and a second « Enregistrer » nobody was told to tap. What it names is said refused; the rest is asked again.
 *
 * @param file The file.
 * @param write The edits, and the version they were made over.
 * @param failures Takes what the file's writes earned.
 * @returns What the engine answered to the write it took; `refused` when it took none.
 */
async function writeTaken(
  file: string, write: SentWrite, failures: FileFailure[],
): Promise<Awaited<ReturnType<typeof writeConfigurationFile>> | "refused"> {
  SETTINGS_STATE.sent.set(file, write);
  let answered;
  try {
    answered = await writeConfigurationFile(file, editsOf(file, write), write.digest);
  } catch (failure) {
    SETTINGS_STATE.sent.delete(file);
    if (!isRequestFailure(failure)) throw failure;
    const about = refuse(file, write, failure);
    failures.push([file, failure]);
    const rest = new Map([...write.values].filter(([identifier]) => !about.has(identifier)));
    return about.size === 0 || rest.size === 0 ? "refused" : writeTaken(file, { ...write, values: rest }, failures);
  }
  if (answered === HELD) return HELD;
  SETTINGS_STATE.sent.delete(file);
  if (answered?.conflict !== true) leave(write);
  return answered;
}

/**
 * Writes every file with pending edits, one after the other, and says what came of it.
 *
 * @param only The one setting to write, named by its label in what is said: the other edits wait. Every one otherwise.
 */
async function writePending(only?: string): Promise<void> {
  const setting = only === undefined ? undefined
    : heldSettings().find((one) => `${one.file}:${one.key}` === only);
  const named: Named = (file) => setting === undefined ? fileName(file) : settingLabel(setting);
  const written: string[] = [];
  const conflicted: string[] = [];
  let waiting: string[] = [];
  const failures: FileFailure[] = [];
  let restart = false;
  // AN EDIT JUST MADE IN THE SAVE THAT WAITS is in it before anything is asked.
  await heldSaveFollowed();
  // WHAT AN EARLIER SAVE LEFT WAITING is sent by this one: « Enregistrer » tapped again asks the server again.
  const kept = heldWrites() > 0;
  for (const file of only === undefined ? changedFiles() : [only.split(":")[0]]) {
    const held = SETTINGS_STATE.sent.get(file);
    // WHAT THE OUTBOX ALREADY HOLDS OF THE FILE goes with the one setting: the two become one write.
    const values = new Map([...SETTINGS_STATE.modifs].filter(([identifier]) => identifier.startsWith(`${file}:`)
      && (only === undefined || identifier === only || held?.values.has(identifier) === true)));
    if (!values.has(only ?? [...values.keys()][0])) continue;
    if (held !== undefined && heldWrites() > 0
      && [...values].every(([identifier, value]) => held.values.has(identifier) && sameValue(held.values.get(identifier), value))) {
      waiting.push(file);
      continue;
    }
    SETTINGS_STATE.refused.delete(`${file}:`);
    const answered = await writeTaken(file, { digest: SETTINGS_STATE.digests.get(file) ?? heldDigest(file), values }, failures);
    if (answered === "refused") continue;
    // HELD: the write stays under way until the outbox has sent it.
    if (answered === HELD) {
      waiting.push(file);
      continue;
    }
    if (answered?.conflict) {
      conflicted.push(file);
      continue;
    }
    written.push(file);
    restart = restart || answered?.restartRequired === true;
  }
  if (kept && waiting.length > 0) {
    await sendHeld();
    // WHAT DEPARTED WAS SETTLED, AND SAID, BY `settle`: only what still waits is said here.
    waiting = waiting.filter((file) => SETTINGS_STATE.sent.has(file));
  }
  // A SAVE OF ONE SETTING judges its own file alone: another's conflict still stands.
  const standing = only === undefined ? [] : SETTINGS_STATE.conflictFiles.filter((file) => file !== only.split(":")[0]);
  SETTINGS_STATE.conflictFiles = [...standing, ...conflicted];
  SETTINGS_STATE.conflict = SETTINGS_STATE.conflictFiles.length > 0;
  // SAID AT THE ANSWER, before what it moved is read again: a page left during that read took the sentence with it.
  const said = [...failedWords(failures, setting === undefined ? undefined : named),
    ...saidOf("panels.setting.conflictToast", conflicted, named),
    ...savedWords(written, restart, named), ...waitingWords(waiting, named)];
  if (said.length > 0) toast?.show({ message: said.join(" ") });
  if (failures.length > 0 || written.length > 0 || conflicted.length > 0) await readAgain();
  else redraw();
}

/**
 * Saves the pending edits; while a save is under way, answers that one.
 *
 * @returns When the save is over.
 */
export function saveEdits(): Promise<void> {
  return SETTINGS_STATE.saving ?? start();
}

/**
 * Saves one setting alone, after the save under way if there is one: what else waits keeps waiting.
 *
 * @param identifier The setting's `<file>:<key>`, its edit filed.
 * @returns When the save is over.
 */
export async function saveSetting(identifier: string): Promise<void> {
  while (SETTINGS_STATE.saving !== null) await SETTINGS_STATE.saving;
  await start(identifier);
}

/**
 * Starts a save, none being under way.
 *
 * @param only The one setting to write; every pending edit otherwise.
 * @returns When the save is over.
 */
function start(only?: string): Promise<void> {
  const save = writePending(only).finally(() => {
    SETTINGS_STATE.saving = null;
    store.touch();
  });
  SETTINGS_STATE.saving = save;
  store.touch();
  return save;
}

/**
 * Settles a held write of a configuration file once the outbox has sent it.
 *
 * @param replayed The write, and what it came back with.
 * @returns Whether the reader was told what it came to.
 */
async function settle({ key, path, body, answer, failure }: Replayed): Promise<boolean> {
  if (!path.startsWith(FILE_ADDRESS)) return false;
  const name = decodeURIComponent(path.slice(FILE_ADDRESS.length).split("?")[0]);
  const file = fileStem(name);
  const { digest, edits } = body as { digest: string; edits: Record<string, unknown> };
  const conflicted = (answer as { conflict?: boolean } | undefined)?.conflict === true;
  // THE VERSION A WRITE TAKEN LEFT, asked before anything is settled: unreachable,
  // this throws, the write stays queued and its next departure settles it.
  const left = failure === undefined && !conflicted ? await digestOnServer(name) : undefined;
  // THE SAVE'S OWN HELD WRITE, if it is the one: a switch or the ranking editor holds writes too.
  const held = SETTINGS_STATE.sent.get(file);
  // The one write may carry a switch's setting beside the save's.
  const write = held !== undefined && held.digest === digest && Object.entries(editsOf(file, held))
    .every(([key, value]) => key in edits && sameValue(edits[key], value)) ? held : undefined;
  if (write !== undefined) SETTINGS_STATE.sent.delete(file);
  if (failure !== undefined) {
    if (write !== undefined) refuse(file, write, failure);
    toast?.show({ message: failedWords([[file, failure]]).join(" ") });
  } else if (left === undefined) {
    if (write !== undefined) {
      SETTINGS_STATE.conflict = true;
      SETTINGS_STATE.conflictFiles = [...new Set([...SETTINGS_STATE.conflictFiles, file])];
    }
    toast?.show({ message: saidOf("screens.settings.replayConflict", [file]).join("") });
  } else {
    await rebaseHeld(path, digest, left, key);
    await renewPins(name, digest, left);
    // WHAT IS WRITTEN LEAVES, a write a later save has since replaced too — save what the write
    // now under way carries with another value: retyped back to the departed one, it still waits.
    const underWay = SETTINGS_STATE.sent.get(file)?.values;
    leave({
      digest,
      values: new Map(Object.entries(edits)
        .map(([one, value]) => [`${file}:${one}`, value] as const)
        .filter(([identifier, value]) => !underWay?.has(identifier) || sameValue(underWay.get(identifier), value))),
    });
    const restart = (answer as { restartRequired?: boolean } | undefined)?.restartRequired === true;
    if (write !== undefined) toast?.show({ message: savedWords([file], restart).join(" ") });
    // WHOEVER SENT IT IS GONE, its page loaded again or left: a switch, the ranking, or a save of the page before.
    else sayInTurn(() => [i18next.t("panels.setting.savedToast", { files: settingsIn(file, Object.keys(edits)) }),
      ...(restart ? [i18next.t("panels.setting.restartToast")] : [])].join(" "));
  }
  await readAgain();
  store.touch();
  return true;
}

onReplayed(settle);
