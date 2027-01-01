// RWK's acts: its mode, a tracker's switch, « Chercher maintenant » and « Prendre ».
//
// WHAT STARTS SEARCHES OR DOWNLOADS ASKS FIRST, saying what it entails; « Éteint » is immediate. Each act is said
// taken at the tap, cannot be fired twice while out, and says what the server answered — never what was hoped.
import i18next from "i18next";
import { sizeOf } from "../../lib/byte-size";
import { takeAct, whileTaken } from "../../lib/act-taken";
import type { Schemas } from "../../lib/contract-schemas";
import { pendingEdits } from "../../lib/pending-edits-door";
import { HELD, read, send, sharedQueryClient } from "../../lib/query-client";
import { RATIO_KEEPER_KEY, RATIO_PASS_KEY, SETTINGS_KEY, TRACKERS_KEY } from "../../lib/query-keys";
import { refusalWords } from "../../lib/refusal";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { settingInWords } from "../../lib/setting-words";
import { dialog, toast } from "../../lib/shell-doors";
import { trackerName } from "../../lib/tracker-name";
import { neverHeldWords } from "../../lib/unsent-words";
import { registerVerb } from "../../lib/verbs";
import type { Tracker } from "./queries";
import type { RatioKeeper, RatioPassState } from "./ratio-reads";
import { reasonWords } from "./ratio-words";

type Mode = Schemas["RwkMode"];

const say = (message: string): void => void toast?.show({ message });

/** The takes asked from this page whose outcome is not known yet. */
const asked = new Map<string, string>();

/**
 * What became of a take asked from this page, once the engine has settled it.
 *
 * @param state The pass as the server answers it.
 * @returns The outcome in words, once; null while it is pending, or when nothing is awaited.
 */
export function settledTake(state: RatioPassState): string | null {
  if (state.pendingRunUid !== null) return null;
  const [id, title] = asked.entries().next().value ?? [];
  if (id === undefined) return null;
  asked.delete(id);
  const candidate = state.last?.candidates.find((one) => one.id === id);
  if (candidate === undefined) return i18next.t("screens.rwk.takeGone");
  if (candidate.taken) return i18next.t("screens.rwk.takeDone", { title });
  return candidate.notTaken === null ? i18next.t("screens.rwk.takeGone")
    : i18next.t("screens.rwk.takeRefused", { why: reasonWords(candidate.notTaken) });
}

/** Asks again every read RWK's acts move. */
async function refresh(keys: readonly (readonly string[])[]): Promise<void> {
  await Promise.all(keys.map((queryKey) => sharedQueryClient?.invalidateQueries({ queryKey })));
}

/** The settings as served, read only when none is held. */
async function catalogue(): Promise<Schemas["SettingsTopic"][]> {
  return await sharedQueryClient?.fetchQuery({
    queryKey: SETTINGS_KEY,
    queryFn: async () => read<Schemas["SettingsTopic"][]>(SETTINGS_KEY[0]),
    staleTime: Number.POSITIVE_INFINITY,
  }) ?? [];
}

/**
 * Writes one RWK setting, the same write Réglages makes, and says what came of it.
 *
 * @param key The setting's key.
 * @param value What it takes.
 * @param done What is said once it is written.
 */
async function writeSetting(key: string, value: string | boolean, done: string): Promise<void> {
  try {
    const topics = await catalogue();
    const setting = topics.flatMap((topic) => topic.settings).find((one) => one.key === key);
    if (setting === undefined) return say(i18next.t("screens.rwk.notWritable"));
    const digest = topics.flatMap((topic) => topic.files).find((file) => file.name === setting.file)?.digest ?? "";
    const answered = await send<{ restartRequired: boolean; conflict: boolean }>(
      "PUT", `/api/v1/config/files/${setting.file}`, { edits: { [key]: value }, digest });
    if (answered === HELD) return sayWriteHeld();
    if (answered?.conflict) {
      say(i18next.t("screens.rwk.savedConflict"));
    } else {
      // An edit of this file waiting over the same version is not conflicted by this write.
      await pendingEdits()?.written(setting.file, digest);
      say(answered?.restartRequired ? i18next.t("screens.rwk.savedRestart") : done);
    }
  } catch (failure) {
    say(refusalWords(failure, "refusals.internal"));
  }
  await refresh([SETTINGS_KEY, RATIO_KEEPER_KEY, RATIO_PASS_KEY]);
}

const keeperHeld = () => sharedQueryClient?.getQueryData<RatioKeeper>(RATIO_KEEPER_KEY);

/** Writes the mode, said in progress meanwhile. */
function writeMode(mode: Mode, control?: Element): Promise<unknown> {
  const done = {
    off: i18next.t("screens.rwk.modeDone.off"), trial: i18next.t("screens.rwk.modeDone.trial"),
    on: i18next.t("screens.rwk.modeDone.on"),
  }[mode];
  return whileTaken("rwk-mode", i18next.t("screens.rwk.modeGoing"), control,
    () => writeSetting("rwk.mode", mode, done));
}

registerVerb("rwk-mode", (value, element) => {
  const mode = value as Mode;
  if (keeperHeld()?.mode === mode) return undefined;
  if (mode === "off") return writeMode(mode, element);
  const trial = mode === "trial";
  dialog?.open({
    heading: i18next.t(trial ? "screens.rwk.confirmTrialTitle" : "screens.rwk.confirmOnTitle"),
    body: [{ type: "paragraph", runs: [{ text: i18next.t(trial ? "screens.rwk.confirmTrial" : "screens.rwk.confirmOn") }] }],
    actions: [
      { text: i18next.t(trial ? "screens.rwk.confirmTrialAct" : "screens.rwk.confirmOnAct"), tone: "primary",
        run: () => writeMode(mode) },
      { text: i18next.t("screens.rwk.cancel"), tone: "ghost", dismiss: true },
    ],
  });
  return undefined;
});

registerVerb("rwk-tracker", (name, element) => {
  const held = keeperHeld()?.trackers.find((one) => one.name === name);
  if (held === undefined) return undefined;
  const on = !held.enabled;
  const tracker = trackerName(name);
  return whileTaken(`rwk-tracker:${name}`, i18next.t("screens.rwk.trackerGoing", { tracker }), element,
    () => writeSetting(`rwk.trackers.${name}.enabled`, on,
      i18next.t(on ? "screens.rwk.trackerOnDone" : "screens.rwk.trackerOffDone", { tracker })));
});

registerVerb("rwk-search", (_value, element) => whileTaken(
  "rwk-search", i18next.t("screens.rwk.searchGoing"), element,
  async () => {
    try {
      const answered = await send("POST", "/api/v1/trackers/ratio-keeper/pass");
      if (answered === HELD) return sayWriteHeld();
      say(i18next.t("screens.rwk.searchQueued"));
    } catch (failure) {
      say(neverHeldWords(failure, "refusals.internal"));
    }
    await refresh([RATIO_PASS_KEY, RATIO_KEEPER_KEY]);
  }));

/**
 * The seeding one take on this tracker owes, in words.
 *
 * @param tracker The tracker's configured name.
 * @returns Its rule, or « the tracker's rules » when none is read.
 */
async function ruleOf(tracker: string): Promise<string> {
  const ratio = sharedQueryClient?.getQueryData<Tracker[]>(TRACKERS_KEY)
    ?.find((one) => one.name === tracker)?.releaseRatio ?? null;
  const held = (await catalogue()).flatMap((topic) => topic.settings)
    .find((one) => one.key === `tracker.providers.${tracker}.economy.min_seed_time`);
  if (held === undefined || held.raw === null) return i18next.t("screens.rwk.rule.unknown");
  const time = settingInWords("duration", held.raw);
  return ratio === null ? i18next.t("screens.rwk.rule.time", { time })
    : i18next.t("screens.rwk.rule.ratioOrTime", { ratio: settingInWords("float", ratio, 1), time });
}

/** Sends one take, and says what the server made of it. */
async function take(id: string, title: string): Promise<void> {
  const end = takeAct(`rwk-take:${id}`, i18next.t("screens.rwk.takeGoing"));
  if (end === null) return;
  try {
    const answered = await send("POST", `/api/v1/trackers/ratio-keeper/candidates/${encodeURIComponent(id)}/take`);
    if (answered === HELD) return sayWriteHeld();
    asked.set(id, title);
    await refresh([RATIO_PASS_KEY, RATIO_KEEPER_KEY]);
    const state = sharedQueryClient?.getQueryData<RatioPassState>(RATIO_PASS_KEY);
    const outcome = state === undefined ? null : settledTake(state);
    // THE TAB MAY HAVE SAID IT ALREADY, on the read this act asked for: « en file » is then never said over it.
    if (outcome !== null) say(outcome);
    else if (asked.has(id)) say(i18next.t("screens.rwk.takeQueued"));
  } catch (failure) {
    say(neverHeldWords(failure, "refusals.internal"));
    await refresh([RATIO_PASS_KEY, RATIO_KEEPER_KEY]);
  } finally {
    end();
  }
}

registerVerb("rwk-take", (id, element) => {
  const candidate = sharedQueryClient?.getQueryData<RatioPassState>(RATIO_PASS_KEY)
    ?.last?.candidates.find((one) => one.id === id);
  if (candidate === undefined) return undefined;
  return whileTaken(`rwk-take-ask:${id}`, null, element, async () => {
    const body = i18next.t("screens.rwk.takeBody", {
      title: candidate.title, size: sizeOf(candidate.sizeBytes), tracker: trackerName(candidate.tracker),
      rule: await ruleOf(candidate.tracker),
    });
    dialog?.open({
      heading: i18next.t("screens.rwk.takeTitle"),
      body: [{ type: "paragraph", runs: [{ text: body }] }],
      actions: [
        { text: i18next.t("screens.rwk.take"), tone: "primary", run: () => take(candidate.id, candidate.title) },
        { text: i18next.t("screens.rwk.cancel"), tone: "ghost", dismiss: true },
      ],
    });
  });
});
