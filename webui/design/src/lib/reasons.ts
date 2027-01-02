// A step's reason, said in the interface's words (K8-G8).
//
// THE ENGINE SENDS A CODE AND ITS FACTS — a name, a count, a path inside the
// staging, an exception's class — and each code owns its sentence under
// `reasons` in the resources. A parameter that is itself a code (a check, a
// category) or a list is worded first, under the same name with « Said ».
import i18next from "i18next";

import { commandName } from "./command-name";
import type { Schemas } from "./contract-schemas";
import { whenOf } from "./owed-words";
import { audioAskedInWords, languagesInWords } from "./real-tracks";

type StepReason = Schemas["StepReason"];
type RunDetail = Schemas["RunDetail"];

/**
 * A disk's name, the same wherever it is named: a configured disk as its
 * configuration names it, the two volumes the pipeline works in by their words.
 *
 * @param id The disk's id.
 * @returns The name.
 */
export const diskName = (id: string): string =>
  i18next.t(`screens.system.disk.${id}`, { defaultValue: id });

/** The code whose three counts make one list of what was found. */
const SCRAPED = "step.scrape.scraped";

/** The code whose `errorClass` is worded by the exception's own class when the catalogue knows it. */
const DETAILS_FAILED = "step.scrape.details_failed";

/** The codes of a medium's files that could not be written, or removed, whose `cause` words what to do. */
const UNWRITTEN: readonly string[] = ["step.scrape.nfo_failed", "step.scrape.former_left"];

/** The code of an archive not extracted, whose `cause` words what to do. */
const NOT_EXTRACTED = "step.clean.extract_failed";

/** The codes of one image not in place, or taken from the video: its `part` and its `cause` are worded. */
const IMAGES: readonly string[] = ["step.scrape.image_missing", "step.scrape.image_stand_in", "step.scrape.image_unread"];

/** The codes that say how long a file is, beside the work it was taken for. */
const SHORTER_KEPT = "step.dispatch.shorter_kept";
const PIECE_HELD = "step.scrape.piece_held";
const LENGTHS: readonly string[] = [PIECE_HELD, SHORTER_KEPT];

/** The code of a copy whose length nothing could read: its `cause` says which copy, the arriving one or the one held. */
const LENGTH_UNREAD = "step.dispatch.length_unread";

/** The code of a trailer that did not come: its `cause` and its next try are worded. */
const TRAILER_MISSING = "step.trailers.missing";

/** The code of a failed identification, and its `cause` when the question for a person could not be recorded. */
const IDENTIFICATION_FAILED = "step.scrape.failed";
const QUESTION_UNWRITTEN = "question_unwritten";

/** The code whose `cause` words the end of its sentence. */
const IDENTITY_UNVERIFIED = "step.dispatch.identity_unverified";

/**
 * The code a sandbox's guard serves when it refuses a destination (row 718), whose sentence is the plain one the run
 * page has always said (`screens.run.dispatchOutsideSandbox`), not the batch line's (which names the item).
 */
const DESTINATION_REFUSED = "step.dispatch.destination_refused";

/** The parameters that name a code, and where its word lives. */
const NAMED: Record<string, string> = {
  check: "checks",
  checks: "checks",
  category: "reasons.category",
  provider: "settings.labels",
};

/**
 * One parameter's value, worded: a code by its word, a list joined.
 *
 * @param name The parameter's name.
 * @param value Its value.
 * @returns The words, or undefined when the value is said as it comes.
 */
function worded(name: string, value: StepReason["params"][string]): string | undefined {
  const where = NAMED[name];
  const word = (one: string) => (where === undefined ? one : i18next.t(`${where}.${one}`, { defaultValue: one }));
  if (Array.isArray(value)) return value.map(word).join(", ");
  return where === undefined ? undefined : word(String(value));
}

/**
 * What a scraped medium got, as one list.
 *
 * @param params The reason's counts: `nfo`, `artwork`, `episodes`.
 * @returns The list in words.
 */
function found(params: StepReason["params"]): string {
  const parts = [
    params.nfo ? i18next.t("reasons.found.nfo") : null,
    params.artwork ? i18next.t("reasons.found.artwork", { count: Number(params.artwork) }) : null,
    params.episodes ? i18next.t("reasons.found.episodes", { count: Number(params.episodes) }) : null,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(", ") : i18next.t("reasons.found.nothing");
}

/**
 * One reason, as a line.
 *
 * @param reason The code and its facts.
 * @returns The sentence; the code itself for one the interface has no word for.
 */
export function reasonInWords(reason: StepReason): string {
  // NOBODY WAS ASKED: the sentence says so, and that the next run asks again.
  if (reason.code === IDENTIFICATION_FAILED && reason.params.cause === QUESTION_UNWRITTEN) {
    return i18next.t(`reasons.${IDENTIFICATION_FAILED}QuestionUnwritten`, reason.params);
  }
  const values: Record<string, unknown> = { ...reason.params };
  for (const [name, value] of Object.entries(reason.params)) {
    const said = worded(name, value);
    if (said !== undefined) values[`${name}Said`] = said;
  }
  if (reason.code === SCRAPED) values.found = found(reason.params);
  // A FAILED DETAILS READ SAYS ITS CAUSE: an exception class the catalogue has words for (a provider's corrupted title)
  // is said in them; any other is the generic sentence naming the class.
  if (reason.code === DETAILS_FAILED) {
    const errorClass = typeof reason.params.errorClass === "string" ? reason.params.errorClass : "Exception";
    const own = `reasons.errorClass.${errorClass}`;
    values.errorClassSaid = i18next.exists(own) ? i18next.t(own) : i18next.t("reasons.errorClass.unknown", { errorClass });
  }
  // A SHEET NOT WRITTEN, or a former one not removed, says what kept it from being, and what to do of it.
  if (UNWRITTEN.includes(reason.code)) {
    const own = `reasons.sheetCause.${String(reason.params.cause)}`;
    values.causeSaid = i18next.t(i18next.exists(own) ? own : "reasons.sheetCause.unknown");
  }
  // AN ARCHIVE NOT EXTRACTED says what kept it from being.
  if (reason.code === NOT_EXTRACTED) {
    const own = `reasons.archiveCause.${String(reason.params.cause)}`;
    values.causeSaid = i18next.t(i18next.exists(own) ? own : "reasons.archiveCause.unknown");
  }
  // A PIECE, OR A COPY MUCH SHORTER, says both lengths, or which one nothing gives.
  if (LENGTHS.includes(reason.code)) {
    const own = `reasons.pieceCause.${String(reason.params.cause)}`;
    if (i18next.exists(own)) values.causeSaid = i18next.t(own);
    const known = [reason.params.minutes, reason.params.expected].map((one) => typeof one === "number");
    const which = known[0] ? (known[1] ? "both" : "minutes") : known[1] ? "expected" : "none";
    values.minutesSaid = i18next.t(`reasons.lengths.${which}`, reason.params);
  }
  // A COPY NOTHING COULD READ says which of the two: both may bear one name.
  if (reason.code === LENGTH_UNREAD) {
    const own = `reasons.lengthCause.${String(reason.params.cause)}`;
    values.causeSaid = i18next.t(i18next.exists(own) ? own : "reasons.lengthCause.unknown", reason.params);
  }
  // AN IMAGE NOT IN PLACE says which one, and what kept it from being.
  if (IMAGES.includes(reason.code)) {
    const own = `reasons.imageCause.${String(reason.params.cause)}`;
    values.partSaid = i18next.t(`reasons.part.${String(reason.params.part)}`, values);
    values.causeSaid = i18next.t(i18next.exists(own) ? own : "reasons.imageCause.unknown");
  }
  // A TRAILER NOT THERE YET says why, and when it is asked for again; one asked for no more says no hour.
  if (reason.code === TRAILER_MISSING) {
    const own = `reasons.trailerCause.${String(reason.params.cause)}`;
    values.causeSaid = i18next.t(i18next.exists(own) ? own : "reasons.trailerCause.unknown");
    values.whenSaid = whenOf(Number(reason.params.at ?? 0));
    if (reason.params.ended !== undefined) return i18next.t(`reasons.${TRAILER_MISSING}Ended`, values);
  }
  // A REASON STORED BEFORE ITS CAUSE EXISTED (or one this build does not know) says the plain fact, never a bare
  // placeholder.
  if (reason.code === IDENTITY_UNVERIFIED) {
    const cause = typeof reason.params.cause === "string" ? reason.params.cause : "";
    const known = cause !== "" && i18next.exists(`reasons.identityCause.${cause}`);
    values.causeSaid = i18next.t(`reasons.identityCause.${known ? cause : "unknown"}`);
  }
  // A DISK IS NAMED AS SYSTÈME NAMES IT, never by its id where it has a name.
  if (typeof reason.params.disk === "string") values.disk = diskName(reason.params.disk);
  if (Array.isArray(reason.params.disks)) values.disksSaid = reason.params.disks.map(diskName).join(", ");
  const beside = besideYear(reason);
  values.othersSaid = worded("checks", beside);
  // THE LANGUAGES ARE NAMED, the ones asked and the ones held, never by their codes.
  if (asksAudio(reason)) {
    values.acceptedSaid = audioAskedInWords(listOf(reason.params.accepted));
    values.foundSaid = languagesInWords(listOf(reason.params.found));
  }
  if (videoBroken(reason)) values.causeSaid = damageOf(reason);
  // STOPPED BY A HAND, named where the server knows whose. REFUSED FOR A YEAR NO SOURCE GIVES: it asks for it.
  const key = isStop(reason) && typeof reason.params.by === "string" ? `${reason.code}By`
    : asksAudio(reason) ? `${reason.code}${listOf(reason.params.episodes).length > 0 ? "Episodes" : ""}${NO_OTHER[String(reason.params.request)] ?? ""}`
    // THE COPY HELD IS DAMAGED TOO: neither is whole, and the words lead to another version.
    : reason.code === SHORTER_KEPT && reason.params.held === "damaged" ? `${reason.code}Damaged`
    : !asksYear(reason) ? reason.code : beside.length > 0 ? `${reason.code}UndatedAmong` : `${reason.code}Undated`;
  if (videoBroken(reason) && !mayKeep(reason)) return brokenOverHeld(reason, values);
  const said = i18next.t(`reasons.${key}`, { ...values, defaultValue: reason.code });
  // THE WHOLE EPISODES OF A PACK do not wait for its broken one: an answer files them without it.
  return otherEpisodes(reason) ? `${said} ${i18next.t(`reasons.${VIDEO_BROKEN}Others`)}` : said;
}

/**
 * One reason in words, only where the catalogue has words for its code.
 *
 * A CARD DRAWS WHAT IT IS SERVED: a code this build's `reasons` catalogue does not hold (a newer server's) would
 * say the bare code, so the caller keeps its own sentence instead.
 *
 * A SANDBOX'S REFUSAL IS SAID PLAINLY (row 718): the folder panel, the journey panel and the run page all word a reason
 * through here, and a page about one folder names no item, so the three say the run page's plain sentence, not the
 * batch line `reasonInWords` gives (which names the item and stays the batch's).
 *
 * @param reason The code and its facts.
 * @returns The sentence; `null` for a code the catalogue has no words for.
 */
export function knownReasonInWords(reason: StepReason): string | null {
  if (reason.code === DESTINATION_REFUSED) return i18next.t("screens.run.dispatchOutsideSandbox");
  return i18next.exists(`reasons.${reason.code}`) ? reasonInWords(reason) : null;
}

/** What a refused verification says is missing when a person can supply it: the film's year. */
const MISSING_YEAR = "year";

/**
 * Whether a step refused a film for a year no source gives: the year is typed, a relaunch changes nothing.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True where the year is what is asked.
 */
export function asksYear(reason: StepReason | null | undefined): boolean {
  return reason?.params?.missing === MISSING_YEAR;
}

/**
 * Whether a step refused a file far too short for its work: the same file is refused again, a relaunch changes nothing.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True where the file is too short.
 */
export function tooShort(reason: StepReason | null | undefined): boolean {
  return reason?.code === PIECE_HELD && reason.params.cause === "short";
}

/**
 * Whether another release can be looked for in place of a file too short: the reason names its `release` only then,
 * as the server takes the answer only then.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True where that is offered, and nothing else about its files.
 */
export function asksAnother(reason: StepReason | null | undefined): boolean {
  return tooShort(reason) && typeof reason?.params.release === "string";
}

/** What a verification asks when the files hold, for certain, none of the audio their request accepts. */
const AUDIO_MISSING = "step.verify.audio_missing";

/** What it asks when a video is empty, unreadable or cut short: the same choice, and a relaunch reads the file again. */
const VIDEO_BROKEN = "step.verify.video_broken";

/** Why no other release can be looked for, by what the server says of it: the ending of the sentence that says so. */
const NO_OTHER: Record<string, string> = { closed: "Closed", shared: "Shared", given_up: "GivenUp", unnumbered: "Unnumbered" };

/**
 * Whether a journey waits on a choice about its files, their audio or a broken video: kept as they are, or set aside
 * for another release.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True where that is what is asked.
 */
export function asksAudio(reason: StepReason | null | undefined): boolean {
  return reason?.code === AUDIO_MISSING || videoBroken(reason);
}

/**
 * Whether a journey stopped on a video that is empty, unreadable or cut short.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True for one.
 */
export function videoBroken(reason: StepReason | null | undefined): boolean {
  return reason?.code === VIDEO_BROKEN;
}

/**
 * Whether another release can be looked for: not where the question says why none can (`NO_OTHER`). Of a file too short,
 * it is the one answer ({@link asksAnother}).
 *
 * @param reason The reason of a journey that waits on that choice.
 * @returns True where it can.
 */
export function mayLookAgain(reason: StepReason | null | undefined): boolean {
  return asksAnother(reason) || (asksAudio(reason) && reason?.params.request === undefined);
}

/**
 * Whether the files can be filed as they are: not a broken video whose work the library holds.
 *
 * @param reason The reason of a journey that waits on that choice.
 * @returns True where that answer is taken.
 */
export function mayKeep(reason: StepReason | null | undefined): boolean {
  return asksAudio(reason) && reason?.params.held === undefined;
}

/**
 * Says a broken video whose work the library holds: why it cannot be kept, then what can be done of it.
 *
 * @param reason The reason.
 * @param values Its worded parameters.
 * @returns The sentences.
 */
function brokenOverHeld(reason: StepReason, values: Record<string, unknown>): string {
  return [
    listOf(reason.params.episodes).length > 0
      ? i18next.t("reasons.step.verify.video_brokenEpisodesHeld", values) : i18next.t("reasons.step.verify.video_brokenHeld", values),
    mayLookAgain(reason) ? i18next.t("reasons.step.verify.video_brokenHeldAgain") : i18next.t("reasons.step.verify.video_brokenHeldNoOther"),
    ...(otherEpisodes(reason) ? [i18next.t("reasons.step.verify.video_brokenOthers")] : []),
  ].join(" ");
}

/**
 * What is wrong with a broken video, in words.
 *
 * @param reason The reason of a journey stopped on one.
 * @returns A part of it that never came, where the server says so; else that it is empty, unreadable or cut short.
 */
const damageOf = (reason: StepReason): string => {
  const own = `reasons.videoDamage.${String(reason.params.cause)}`;
  return i18next.t(i18next.exists(own) ? own : "reasons.videoDamage.unknown");
};

/**
 * Whether an answer files the whole episodes of a pack without its broken one.
 *
 * @param reason The reason of a journey that waits on that choice.
 * @returns True where some are whole.
 */
export function otherEpisodes(reason: StepReason | null | undefined): boolean {
  return videoBroken(reason) && Number(reason?.params.others ?? 0) > 0;
}

/**
 * Whether they are filed by an answer of their own: where another release can be looked for, looking for it files them.
 *
 * @param reason The reason of a journey that waits on that choice.
 * @returns True where that answer is taken.
 */
export function mayLeaveBroken(reason: StepReason | null | undefined): boolean {
  return otherEpisodes(reason) && !mayLookAgain(reason);
}

/** A parameter that is a list, as one: empty for any other. */
export const listOf = (value: StepReason["params"][string] | undefined): string[] =>
  Array.isArray(value) ? value.map(String) : [];

/** What a journey says when its folder is not found since a step was cut short. */
const FOLDER_LOST = "step.folder_lost";

/**
 * Whether a journey stands on a folder nothing proves: it has none to set aside, and is given up by itself.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True where the folder is not found.
 */
export function folderLost(reason: StepReason | null | undefined): boolean {
  return reason?.code === FOLDER_LOST;
}

/** What a journey says when what it carries is neither a film nor a show: a game, a disc image. */
const NOT_A_MEDIUM = "step.not_a_medium";

/** What a journey says when a video was cut in the download: it is held before its copy, its torrent in the client. */
const SIZE_DIFFERS = "step.ingest.size_differs";

/** What a card says of its journey, for {@link abandonedInPlace}. */
interface Stopped {
  failedReason?: StepReason | null;
  mediaId?: string | null;
  acquisitionId?: string | null;
}

/**
 * Whether « Abandonner » ends the card's journey and moves nothing on the disk: its folder is not found, nothing of it
 * was copied yet, or what it carries is no medium, which stays where it is. A release a request brought in a folder is set aside with it. Either
 * way the request goes on: the server searches another release.
 *
 * @param card The card.
 * @returns True when nothing is to be moved.
 */
export function abandonedInPlace(card: Stopped): boolean {
  if (folderLost(card.failedReason) || card.failedReason?.code === SIZE_DIFFERS) return true;
  return card.failedReason?.code === NOT_A_MEDIUM && (card.mediaId == null || card.acquisitionId == null);
}

/** What a correction says when another library folder bears the name it gives: that folder, in its `folder`. */
const FOLDER_TAKEN = "step.scrape.library_folder_taken";

/**
 * Whether a step was refused for the name another library folder bears.
 *
 * @param reason The step's own reason.
 * @returns True where the reason names that folder.
 */
export function namesFolderTaken(reason: StepReason): boolean {
  return reason.code === FOLDER_TAKEN;
}

/**
 * Whether a clean was refused for the archives it left: its sentence names them.
 *
 * @param reason The step's own reason.
 * @returns True for one.
 */
export function namesArchives(reason: StepReason): boolean {
  return /^step\.clean\.(extract_|archives_left)/.test(reason.code);
}

/** The checks the year typed answers: the film's sheet, and the folder its year names. */
const YEAR_CHECKS = ["nfo_valid", "dir_naming"];

/**
 * What a film refused for its year fails besides: typing the year alone would not send it on.
 *
 * @param reason The step's own reason.
 * @returns The other checks' names, none where the year is all.
 */
function besideYear(reason: StepReason): string[] {
  const { checks } = reason.params;
  return Array.isArray(checks) ? checks.map(String).filter((check) => !YEAR_CHECKS.includes(check)) : [];
}

/** The code of a journey stopped on purpose: its step did not fail. */
const STOPPED = "step.stopped";

/**
 * Whether a step's reason is that a person stopped the journey, never a failure.
 *
 * @param reason The step's own reason, if it served one.
 * @returns True for a stop asked by hand.
 */
export function isStop(reason: StepReason | null | undefined): boolean {
  return reason?.code === STOPPED;
}

/**
 * What a card stopped on purpose says: at which step, and by whom when the server knows it.
 *
 * @param reason The stop.
 * @param step The pipeline step it was on; absent at the Plex check, which is no step of the pipeline.
 * @returns The sentence.
 */
export function stopInWords(reason: StepReason, step: string | undefined): string {
  if (step === undefined) return reasonInWords(reason);
  const named = { step: i18next.t(`screens.run.step.${step}`), by: String(reason.params.by ?? "") };
  return i18next.t(named.by === "" ? "surfaces.card.stoppedStep" : "surfaces.card.stoppedStepBy", named);
}

/**
 * What a card's failed step says in full: the reason's whole sentence with its way out, else the step's own sentence.
 *
 * THE ONE WORDING OF THE WHOLE SENTENCE, for the folder panel and the journey panel (the card says a short cause) and
 * which the run page's `runErrorInWords` words by the same `knownReasonInWords`: a reason this build has no words for
 * says the step alone, never an empty line.
 *
 * @param step The pipeline step that failed.
 * @param reason The step's own reason, if it served one.
 * @returns The sentence.
 */
export function failureInWords(step: string, reason: StepReason | null | undefined): string {
  const said = reason ? knownReasonInWords(reason) : null;
  return said ?? i18next.t("surfaces.card.failedStep", { step: i18next.t(`screens.run.step.${step}`) });
}

/**
 * One reason in a few words, only where the catalogue holds a short form for its code.
 *
 * A SMALL SURFACE (a card) SAYS THE CAUSE, NOT THE SENTENCE: the long sentence, with its name and its way out, is said
 * on the two panels and the run page. A code's short forms live under `reasons.short.<code>`, one line per value of
 * the reason's `cause`, and the line `unknown` says a reason served with no cause or a cause this build does not
 * know. A short form carries no name and no full stop, and its way out in a few words at most; the checks a verification refused for are its cause.
 *
 * @param reason The code and its facts.
 * @returns The few words; `null` for a code the catalogue holds no short form for.
 */
export function shortReasonInWords(reason: StepReason): string | null {
  const group = `reasons.short.${reason.code}`;
  const cause = typeof reason.params.cause === "string" ? reason.params.cause : "";
  if (asksYear(reason)) {
    const beside = besideYear(reason);
    return i18next.t(`${group}.${beside.length > 0 ? "undatedAmong" : "undated"}`, { othersSaid: worded("checks", beside) });
  }
  const episodes = listOf(reason.params.episodes);
  if (asksAudio(reason) && episodes.length > 0) return i18next.t(`${group}.episodes`, { episodesSaid: episodes.join(", "), causeSaid: damageOf(reason) });
  if (cause !== "" && i18next.exists(`${group}.${cause}`)) return i18next.t(`${group}.${cause}`);
  const checksSaid = worded("checks", reason.params.checks ?? []);
  return i18next.exists(`${group}.unknown`) ? i18next.t(`${group}.unknown`, { ...reason.params, checksSaid, providerSaid: worded("provider", reason.params.provider ?? ""), ...(videoBroken(reason) ? { causeSaid: damageOf(reason) } : {}) }) : null;
}

/**
 * Whether a passage's failure is a destination a sandbox's guard refused (row 718).
 *
 * @param run The passage.
 * @returns True for that refusal, whose one plain sentence says it whole.
 */
function refusedOutsideSandbox(run: Partial<Pick<RunDetail, "errorCode" | "errorParams">>): boolean {
  return run.errorCode === "dispatch_refused" && run.errorParams?.refusal === "outside_sandbox";
}

/**
 * The failure a passage recorded, in the reader's words.
 *
 * A FAILURE THE ENGINE COMPOSED (a timeout) ARRIVES AS A CODE AND ITS FACTS, worded under
 * `screens.run.errors`; the English line it keeps in `error` is the log's. A FAILURE WITH NO CODE is an exception's
 * text or a program's output, in English: it is said to be an unexpected error, and its text is the detail folded
 * under the words (`runErrorDetail`).
 *
 * @param run The passage.
 * @returns The failure in words; `null` when the passage recorded none.
 */
export function runErrorInWords(run: Pick<RunDetail, "error" | "errorCode" | "errorParams" | "failedReason">): string | null {
  // A DESTINATION A SANDBOX'S GUARD REFUSED (row 718) is said plainly: the `reason` beside it is the guard's raw line.
  if (refusedOutsideSandbox(run))
    return i18next.t("screens.run.dispatchOutsideSandbox");
  // A FAILURE THAT SAID WHY (row 949) carries the step's own reason, typed: said as the batch passage says it, never
  // as « refusé (skipped) : Replace blocked… ». A code this build has no words for keeps the code's own sentence.
  const own = run.failedReason ? knownReasonInWords(run.failedReason) : null;
  if (own !== null) return own;
  // THE NIGHTLY CHECK'S REPORT is no failure: the page says it apart (`coherenceReport`).
  if (run.errorCode === COHERENCE_CHECKED) return null;
  if (run.errorCode === HEALTH_ANOMALIES) return healthInWords(run.errorParams ?? {});
  if (run.errorCode) return i18next.t(`screens.run.errors.${run.errorCode}`, wordedFacts(run.errorParams ?? {}));
  return run.error ? i18next.t("screens.run.errors.engine_error") : null;
}

/** What separates the checks a verification failed, in the one line the engine records them in. */
const CHECKS_SEPARATOR = /[;,]\s*/;

/**
 * A failure's facts, the ones that are the engine's own codes said in words: its step, its checks.
 *
 * @param facts The facts, as recorded.
 * @returns What the failure's sentence is given.
 */
function wordedFacts(facts: NonNullable<RunDetail["errorParams"]>): Record<string, unknown> {
  const { step, checks } = facts;
  return {
    ...facts,
    ...(typeof step === "string"
      ? { step: i18next.t(`screens.run.step.${step}`, { defaultValue: commandName(step) }) } : {}),
    ...(typeof checks === "string"
      ? { checks: [...new Set(checks.split(CHECKS_SEPARATOR).filter(Boolean).map((check) =>
        i18next.t(`checks.${check}`, { defaultValue: i18next.t("screens.run.checkUnknown") })))].join(", ") } : {}),
  };
}

/** The code the nightly check of what the screens say puts on every run it ends. */
const COHERENCE_CHECKED = "coherence_checked";

/** What the nightly check found: its sentences, and one line per kind of anomaly. */
export interface CoherenceReport {
  summary: string[];
  found: string[];
}

/**
 * What the nightly check of what the screens say found, in words.
 *
 * @param run The passage.
 * @returns Nothing found or how many, what could not be read and what is not read at night, then each kind of
 *   anomaly with its count and the titles it is about; `null` for a passage of anything else.
 */
export function coherenceReport(run: Pick<RunDetail, "errorCode" | "errorParams">): CoherenceReport | null {
  if (run.errorCode !== COHERENCE_CHECKED) return null;
  const facts = run.errorParams ?? {};
  const count = Number(facts.count);
  const unread = Boolean(facts.client_unread);
  const summary: string[] = [];
  if (count > 0) summary.push(i18next.t("screens.run.coherence.found", { count }));
  // « Nothing found » is not said over a part that could not be read.
  else if (!unread) summary.push(i18next.t("screens.run.coherence.nothing"));
  if (unread) summary.push(i18next.t("screens.run.coherence.clientUnread"));
  summary.push(i18next.t("screens.run.coherence.disks"));
  // The rules are the facts named in capitals; their titles, the same name and `_titles`.
  const found = Object.keys(facts).filter((name) => /^[A-Z_]+$/.test(name)).map((rule) => {
    const titles = facts[`${rule}_titles`];
    const said = {
      what: i18next.t(`screens.run.coherence.rules.${rule}`, { defaultValue: i18next.t("screens.run.coherence.other") }),
      number: facts[rule],
    };
    return titles === undefined
      ? i18next.t("screens.run.coherence.itemNoTitle", said)
      : i18next.t("screens.run.coherence.item", { ...said, titles });
  });
  return { summary, found };
}

/** The code of a health check that found something. */
const HEALTH_ANOMALIES = "health_anomalies";

/** The fact of a health check whose row kept the count of its findings and not which. */
const HEALTH_UNRECORDED = "unrecorded";

/** What a health check can find, in the order it is said: each a fact of the run, absent when not found. */
const HEALTH_FINDINGS = ["services", "disks", "log_errors", "log_unreadable", "media_owed", "plex_gone", "backup_old"] as const;

/**
 * The services a health check found down, each by the name the screens give it.
 *
 * @param ids Their ids, joined by a comma.
 * @returns Their names; an id nothing names stays as it came.
 */
function servicesNamed(ids: string): string {
  const nameOf = (id: string): string =>
    i18next.t(["screens.system.service", "screens.system.dependency"].map((path) => `${path}.${id}`), { defaultValue: id });
  return ids.split(", ").map(nameOf).join(", ");
}

/**
 * What a failed health check found, in sentences.
 *
 * THE RUN SAYS WHAT WAS WRONG, not only that something was: a failed check that carried a counter alone sent its
 * reader to the log.
 *
 * @param facts The run's facts: `count`, and whichever of the findings the check made.
 * @returns How many anomalies, then one sentence per kind found.
 */
function healthInWords(facts: NonNullable<RunDetail["errorParams"]>): string {
  const count = Number(facts.count);
  const said = [
    Number.isFinite(count) && count > 0
      ? i18next.t("screens.run.health.found", { count })
      : i18next.t(`screens.run.errors.${HEALTH_ANOMALIES}`),
  ];
  for (const finding of HEALTH_FINDINGS) {
    const fact = finding === "services" && typeof facts.services === "string" ? servicesNamed(facts.services) : facts[finding];
    if (fact === undefined || fact === null) continue;
    said.push(i18next.t(`screens.run.health.${finding}`, typeof fact === "number" ? { count: fact } : { [finding]: fact }));
  }
  // A CHECK RECORDED BEFORE ITS FINDINGS WERE KEPT says so: its row holds how many anomalies and not which.
  if (facts[HEALTH_UNRECORDED]) said.push(i18next.t("screens.run.health.unrecorded"));
  return said.join(" ");
}

/** The codes whose technical text says more than their words: it is kept as a detail under them. */
const DETAILED_CODES: ReadonlySet<string> = new Set([
  "engine_error", "config_invalid", HEALTH_ANOMALIES, COHERENCE_CHECKED,
  // THEIR WORDS NAME THE ACT; what the engine answered about it is English, and stands in the detail.
  "ingest_refused", "sort_refused", "clean_failed", "scrape_failed", "enforce_failed",
  "verify_blocked", "verify_blocked_at_dispatch", "dispatch_refused", "torrent_not_completed",
]);

/**
 * The engine's own text of a failure, when the words drawn above it are a code's and the text adds to them.
 *
 * @param run The passage.
 * @returns The text, as recorded; `null` when there is none, or the code keeps none worth showing.
 */
export function runErrorDetail(run: Pick<RunDetail, "error" | "errorCode"> & Partial<Pick<RunDetail, "errorParams">>): string | null {
  if (run.errorCode && !DETAILED_CODES.has(run.errorCode)) return null;
  // THE GUARD'S LINE ADDS NOTHING to the plain sentence, and is never shown on that page, folded or not.
  if (refusedOutsideSandbox(run)) return null;
  // « the job exited 1 » is all such a row kept: it adds nothing to the words above it.
  if (run.errorParams?.[HEALTH_UNRECORDED]) return null;
  return run.error ? run.error : null;
}
