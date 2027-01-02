// Système's lines, composed from the facts the server answers.
//
// THE WIRE CARRIES CODES AND FIGURES (K8-G1, G2, G10), never a sentence: a name is
// the interface's word for an id, a state its word for a code, and a second line is
// built here from the figures and instants the fact holds. A figure the server does
// not give is not drawn.
import i18next from "i18next";

import { momentOf } from "../../lib/clock";
import { written } from "../../lib/byte-size";
import { scheduleInWords } from "../../lib/setting-words";
import type { Schemas } from "../../lib/contract-schemas";
import { askedAt, sourceName, type RecommendationSource } from "../../lib/recommendation-sources";
import type { FactRow } from "../../ui/fact-rows";
import { factTone } from "./state-words";
import { diskName } from "../../lib/reasons";
import { commandName } from "../../lib/command-name";

type ServiceFact = Schemas["ServiceFact"];
type DependencyFact = Schemas["DependencyFact"];
type DiskFact = Schemas["DiskFact"];
type IndexFact = Schemas["IndexFact"];
type SchedulerFact = Schemas["SchedulerFact"];

/** Seconds in the units an age is said in. */
const MINUTE = 60;
const HOUR = 3600;
const DAY = 86400;

/** What an age is said with: the interface's own words, by count. */
type SayAge = (key: string, options?: { count: number }) => string;

/**
 * One age, in the words the interface says it in.
 *
 * ROUNDED DOWN TO THE UNIT THAT MATTERS, never printed in seconds: the reader
 * decides « is this normal » on the order of magnitude, and « il y a 295 834 s »
 * makes that arithmetic theirs instead of the interface's.
 *
 * @param seconds How long ago, or null when the fact has no age.
 * @param say The translator.
 * @returns The age in words, or an empty string when there is none.
 */
export function ageInWords(seconds: number | null | undefined, say: SayAge): string {
  if (seconds === null || seconds === undefined) return "";
  if (seconds < MINUTE) return say("screens.system.ageNow");
  if (seconds < HOUR) {
    return say("screens.system.ageMinutes", { count: Math.floor(seconds / MINUTE) });
  }
  if (seconds < DAY) return say("screens.system.ageHours", { count: Math.floor(seconds / HOUR) });
  return say("screens.system.ageDays", { count: Math.floor(seconds / DAY) });
}

/**
 * Since when a component is as it is, or when it was last looked at.
 *
 * @param fact The service or the dependency.
 * @returns The line, or none when the server holds no instant for it.
 */
function componentLine(fact: ServiceFact | DependencyFact): string | undefined {
  // WHAT WAS NOT LOOKED AT SAYS WHEN IT LAST WAS: « depuis » would claim a state
  // nobody holds, and « vu » that it answered then — `checkedAt` is the look, not an answer.
  if (fact.state === "unknown") {
    return fact.checkedAt === null
      ? i18next.t("screens.system.unknownNever")
      : i18next.t("screens.system.unknownSeen", { time: momentOf(fact.checkedAt) });
  }
  if (fact.since === null) return undefined;
  const key = fact.state === "offline" ? "screens.system.downSince" : "screens.system.since";
  return i18next.t(key, { time: momentOf(fact.since) });
}

/**
 * One component's row: its name, its state in one word, since when.
 *
 * @param fact The component.
 * @param label Its name in the interface.
 * @returns The row.
 */
function componentRow(fact: ServiceFact | DependencyFact, label: string): FactRow {
  return {
    label,
    value: i18next.t(`states.${fact.state}`),
    tone: factTone(fact),
    secondaryLine: componentLine(fact),
  };
}

/**
 * One service's row.
 *
 * @param fact The service.
 * @returns The row.
 */
export const serviceRow = (fact: ServiceFact): FactRow =>
  componentRow(fact, i18next.t(`screens.system.service.${fact.id}`));

/**
 * One dependency's row: its name, its state, « sign-in only » for a Plex that serves nothing else, or « disabled »
 * for a torrent client the configuration switched off.
 *
 * @param fact The dependency.
 * @returns The row.
 */
export function dependencyRow(fact: DependencyFact): FactRow {
  const label = i18next.t(`screens.system.dependency.${fact.id}`);
  // SERVING THE SIGN-IN ALONE IS NEITHER « JOIGNABLE » NOR A FAULT: nothing asks that Plex here
  // (`web.plex_sign_in_only`), so no state is claimed and no tone is worn.
  if (fact.restriction === "sign_in_only") {
    return { label, value: i18next.t("screens.system.signInOnly"), tone: "neutral" };
  }
  // A CLIENT THE CONFIGURATION SWITCHED OFF IS NOT « INCONNU »: nobody asks it, and that is said.
  if (fact.restriction === "disabled") {
    return { label, value: i18next.t("screens.system.disabled"), tone: "neutral" };
  }
  // A PROVIDER THAT REFUSES ITS KEY ANSWERS ([947]): « ne répond pas » sent its reader to wait for what
  // only a new key repairs. The server tells the two apart and this row words what it served.
  if (fact.state === "offline" && fact.keyRefused === true) {
    return {
      label,
      value: i18next.t("screens.system.keyRefused"),
      tone: "alert",
      secondaryLine: fact.since === null
        ? undefined
        : i18next.t("screens.system.keyRefusedSince", { time: momentOf(fact.since) }),
    };
  }
  return componentRow(fact, label);
}

/**
 * The rows of one dependency: its own, then for a Plex that answers, the folders none of its sections covers.
 *
 * SAID ONCE, WITH WHAT TO ADD. A medium filed there never shows in Plex, and it was only learnt from the card of
 * each one, after its filing: the line names the categories and the folders to add.
 *
 * @param fact The dependency.
 * @returns The rows.
 */
export function dependencyRows(fact: DependencyFact): FactRow[] {
  const uncovered = fact.withoutSection ?? [];
  if (uncovered.length === 0) return [dependencyRow(fact)];
  const folders = uncovered.map(({ category, folder }) =>
    `${i18next.t(`settings.subjects.${category}`, { defaultValue: category })} (${folder})`);
  return [dependencyRow(fact), {
    label: i18next.t("screens.system.noSection"),
    value: i18next.t("screens.system.noSectionCount", { count: uncovered.length }),
    tone: "warning",
    fact: "plex-no-section",
    secondaryLine: i18next.t("screens.system.noSectionLine", { count: uncovered.length, folders: folders.join(" · ") }),
  }];
}

// A disk's name lives with the reasons that name disks; the system screen reads the same one.
export { diskName };

/** The tone each refresh outcome wears: a refusal and an outage alert, a source never asked is no fault yet. */
const SOURCE_TONE: Record<RecommendationSource["outcome"], string> = {
  answered: "success",
  refused: "alert",
  unreachable: "alert",
  never_asked: "neutral",
};

/**
 * A recommendation source's row, beside the dependencies: how the last suggestions refresh's ask of it ended.
 *
 * READ, NEVER DERIVED (row 916): the refresh tells a refusal of our key from an outage, the server serves it, and
 * this row words the code. « Joignable » over a source that refuses every call would hide why Découvrir is empty.
 *
 * @param source The source, as the server serves it.
 * @returns The row; its line says when it was last tried, in the reader's local time.
 */
export function sourceRow(source: RecommendationSource): FactRow {
  return {
    label: i18next.t("screens.system.source.label", { provider: sourceName(source) }),
    value: i18next.t(`screens.system.source.${source.outcome}`),
    tone: SOURCE_TONE[source.outcome],
    secondaryLine: source.at === null ? undefined : i18next.t("screens.system.source.lastTry", { time: askedAt(source) }),
  };
}

/**
 * What a temporary entry is left of, from the prefix it was written with.
 *
 * @param prefix The prefix.
 * @returns The words; the prefix itself when none exists.
 */
export const orphanKind = (prefix: string): string =>
  i18next.t(`screens.system.orphanPrefix.${prefix}`, { defaultValue: prefix });

/** The bytes of one unit of the two floor settings: the engine reads them in binary gigabytes. */
const FLOOR_UNIT = 1024 ** 3;

/**
 * A disk's floor, as the person wrote it in the settings.
 *
 * ONE FIGURE ON BOTH SCREENS. The setting reads « 100 » and « 20 »; the served floor is that figure in the
 * engine's binary unit, and written like any size it came out « 107 Go » and « 21 Go », two figures for one rule.
 *
 * @param floorBytes The served floor.
 * @returns The figure of the setting, with its unit.
 */
function floorAsSet(floorBytes: number): string {
  const set = floorBytes / FLOOR_UNIT;
  return i18next.t("screens.system.diskFloor", { figure: written(set, Number.isInteger(set) ? 0 : 1) });
}

// How many of the floor's units make the next one up.
const NEXT_UNIT = 1024;
// Under this figure a decimal is kept: 19,6 beside a floor of 20 must not round to it.
const WHOLE_FROM = 100;

/**
 * A disk's free space or size, in the unit its floor is set in.
 *
 * THE THREE FIGURES OF THE LINE COMPARE. The floor is the setting's figure, which the engine applies in binary
 * gigabytes; written in decimal ones beside it, a free space UNDER the floor read above it (« 21 Go libres ·
 * seuil 20 Go » on a disk the chip rightly said nearly full).
 *
 * @param bytes The byte count.
 * @returns The size, in the floor's unit or the next one up.
 */
function inFloorUnits(bytes: number): string {
  const gigabytes = bytes / FLOOR_UNIT;
  // THE DIVISION IS BINARY, SO IS THE NAME: « 2,9 To » for 2,86 Tio (3,15 To) named a unit the figure is not in,
  // where Trackers writes the same division « Gio » and « Tio ».
  const [value, unit] = gigabytes >= NEXT_UNIT ? [gigabytes / NEXT_UNIT, "tib"] : [gigabytes, "gib"];
  return i18next.t("screens.torrents.size", {
    value: written(value, value >= WHOLE_FROM ? 0 : 1), unit: i18next.t(`screens.torrents.units.${unit}`),
  });
}

/**
 * One disk's row: its name, its state, and the room its figures say against the floor that state was read by.
 *
 * THE LINE STATES THE RULE BEHIND THE WORD (row 905): « de la place » at 97 % full said nothing of the floor the
 * engine holds the disk to; the server serves that floor, and the line says it beside the free space.
 *
 * @param fact The disk.
 * @returns The row.
 */
export function diskRow(fact: DiskFact): FactRow {
  let line: string | undefined;
  if (fact.state === "offline") line = i18next.t("screens.system.diskUnmounted");
  else if (fact.freeBytes !== null) {
    const free = inFloorUnits(fact.freeBytes);
    const floor = floorAsSet(fact.floorBytes);
    line = fact.totalBytes === null
      ? i18next.t("screens.system.diskSpaceNoTotal", { free, floor })
      : i18next.t("screens.system.diskSpace", { free, total: inFloorUnits(fact.totalBytes), floor });
  }
  return {
    label: diskName(fact.id),
    value: i18next.t(`states.${fact.state}`),
    tone: factTone(fact),
    secondaryLine: line,
  };
}

/**
 * A count with its words, the figure written in the interface's language.
 *
 * @param key The key, plural.
 * @param count The count.
 * @returns The phrase.
 */
const counted = (key: string, count: number): string =>
  i18next.t(key, { count, figure: written(count, 0) });

/** The parts that count media by their kind, whatever category holds them. */
const BY_KIND = ["movies", "shows"];

/**
 * What an index figure's second line says.
 *
 * @param fact The figure.
 * @returns The line, or none.
 */
function indexLine(fact: IndexFact): string | undefined {
  if (fact.id === "last_scan") {
    const said = [
      fact.mode === null ? null : i18next.t(`screens.system.scanMode.${fact.mode}`, { defaultValue: fact.mode }),
      fact.at === null ? null : momentOf(fact.at),
    ].filter(Boolean).join(" · ");
    // A WALK THE BULK-CHANGE GUARD FROZE (row 804) says what its sample counted and what lifts it: before, it read
    // « échoué » like any failure and the way out was said on the command line alone.
    if (fact.state === "frozen") {
      const frozen = i18next.t("screens.system.scanFrozen", {
        gone: fact.parts?.gone ?? 0, changed: fact.parts?.changed ?? 0,
        unreadable: fact.parts?.unreadable ?? 0, asked: fact.parts?.asked ?? 0,
      });
      return said ? `${said} — ${frozen}` : frozen;
    }
    return said || undefined;
  }
  const parts = Object.entries(fact.parts ?? {})
    .map(([name, count]) => counted(`screens.system.indexPart.${name}`, count));
  // FILMS AND SHOWS ARE COUNTED BY KIND, OVER EVERY CATEGORY, and the line says so: the library's pills count
  // the « Films » and « Séries » CATEGORIES, and the two pairs of figures read as one count said twice
  // (the rehearsal's screen reading, finding 8).
  if (parts.length > 0) {
    const said = parts.join(" · ");
    return BY_KIND.some((kind) => kind in (fact.parts ?? {}))
      ? i18next.t("screens.system.indexEveryCategory", { parts: said }) : said;
  }
  if (fact.id === "items" || fact.count === null) return undefined;
  return fact.count === 0
    ? i18next.t(`screens.system.indexNothing.${fact.id}`)
    : counted(`screens.system.indexSome.${fact.id}`, fact.count);
}

/**
 * The media a figure of the index counts, by name: the first few, then how many others.
 *
 * @param fact The figure.
 * @returns Them, or undefined where the server names none.
 */
function namedTitles(fact: IndexFact): string | undefined {
  const names = fact.titles ?? [];
  if (names.length === 0) return undefined;
  const others = (fact.count ?? 0) - names.length;
  const titles = names.join(", ");
  return others > 0 ? i18next.t("screens.system.indexNamedMore", { count: others, figure: written(others, 0), titles }) : titles;
}

/** The figures whose « none » is said in the masculine. */
const MASCULINE_FIGURES: ReadonlySet<IndexFact["id"]> = new Set(["soft_deleted", "unidentified", "without_french"]);

/**
 * One row of the index's health: a quantity, or a state with what it counts.
 *
 * @param fact The figure.
 * @returns The row.
 */
export function indexRow(fact: IndexFact): FactRow {
  // « aucun fichier », « aucun titre »: the word agrees with what the row counts.
  const context = MASCULINE_FIGURES.has(fact.id) ? "masculine" : undefined;
  // THE LIBRARY'S SIZE IS A QUANTITY, not a state: it carries its figure.
  const value = fact.id === "items"
    ? counted("screens.system.indexTitles", fact.count ?? 0)
    : fact.state === null
      ? i18next.t("screens.run.outcome.running")
      : i18next.t(`states.${fact.state}`, { context });
  // WRITES WAITING TO BE PROPAGATED ARE NOT « TO CLEAN »: no maintenance act cleans them (« Nettoyer les écritures
  // traitées » removes the processed ones only); the index's next write propagates them, and the row says which.
  if (fact.id === "outbox" && (fact.count ?? 0) > 0) {
    return {
      label: i18next.t("screens.system.indexFact.outbox"),
      value: i18next.t("screens.system.outboxWaiting"),
      tone: "info",
      // SINCE WHEN THE OLDEST WAITS (preprod reading): « 1 écriture à propager » read the same of a write
      // published three days before as of one published a second ago.
      secondaryLine: [
        indexLine(fact),
        ...(fact.at === null ? [] : [i18next.t("screens.system.outboxOldest", { moment: momentOf(fact.at) })]),
        i18next.t("screens.system.outboxPropagatedBy"),
      ].join(" — "),
    };
  }
  // FILES GONE ARE A FIGURE, with nothing to do: no act clears them, and one that comes back is known again.
  if (fact.id === "soft_deleted" && fact.state === null) {
    return {
      label: i18next.t("screens.system.indexFact.soft_deleted"),
      value: counted("screens.system.indexSome.soft_deleted", fact.count ?? 0),
      tone: "info",
      secondaryLine: i18next.t("screens.system.filesGoneKept"),
    };
  }
  // FILES WITH NO FRENCH TRACK ARE A FIGURE TOO: no act of this page gives a file the track it lacks. HOW MANY CANNOT BE
  // SAID stands beside it, a file that names no language being neither right nor wrong.
  if (fact.id === "without_french") {
    const unnamed = fact.parts?.unnamed ?? 0;
    return {
      label: i18next.t("screens.system.indexFact.without_french"),
      value: fact.state === null ? counted("screens.system.indexSome.without_french", fact.count ?? 0) : value,
      tone: factTone(fact) ?? "info",
      secondaryLine: [
        fact.count === 0 ? i18next.t("screens.system.indexNothing.without_french") : i18next.t("screens.system.withoutFrenchRead"),
        ...(unnamed === 0 ? [] : [counted("screens.system.indexPart.unnamed", unnamed)]),
      ].join(" — "),
    };
  }
  return {
    label: i18next.t(`screens.system.indexFact.${fact.id}`),
    value,
    tone: factTone(fact) ?? "info",
    // THE MEDIA COUNTED ARE NAMED: « 1 invalide » said there was one, and nothing said which.
    secondaryLine: [indexLine(fact), namedTitles(fact)].filter(Boolean).join(" — ") || undefined,
  };
}

/** The job that asks the recommendation sources. */
const SUGGESTIONS_REFRESH: SchedulerFact["id"] = "suggestions-refresh";

/**
 * Whether the last refresh of the suggestions went well and asked no source: a deck still fresh is not asked again.
 *
 * « Dernier passage entier : 02 h 11 » stood beside « Trakt · dernier essai le 25 décembre », and nothing said why
 * the two dates differ.
 *
 * @param fact The job.
 * @param sources The recommendation sources, each with when it was last asked (in whole seconds).
 * @returns True when no source was asked since the pass began.
 */
function askedNothing(fact: SchedulerFact, sources: readonly RecommendationSource[]): boolean {
  if (fact.id !== SUGGESTIONS_REFRESH || fact.lastOutcome !== "success" || fact.lastAt === null) return false;
  const began = Math.floor(fact.lastAt);
  return sources.every((source) => source.at === null || source.at < began);
}

/**
 * When a job last ran, as its row says it.
 *
 * A LATE JOB SAYS HOW LONG AGO — the duration is the whole of what one needs —
 * and an hourly job on time says the moment.
 *
 * @param fact The job.
 * @param now The moment it is read at, in milliseconds.
 * @param sources The recommendation sources as last read, or undefined while nobody can tell.
 * @returns The phrase.
 */
function lastPass(fact: SchedulerFact, now: number, sources?: readonly RecommendationSource[]): string {
  if (fact.lastAt === null) {
    return i18next.t(fact.enabled ? "screens.system.noPassYet" : "screens.system.noPassOff");
  }
  const when = fact.state === "late"
    ? ageInWords(Math.max(0, now / 1000 - fact.lastAt), i18next.t.bind(i18next) as SayAge)
    : momentOf(fact.lastAt);
  if (sources !== undefined && askedNothing(fact, sources)) return i18next.t("screens.system.lastPassNothingToAsk", { when });
  const key = fact.lastOutcome === "error" || fact.lastOutcome === "killed"
    ? "screens.system.lastPassFailed"
    : fact.lastOutcome === "incomplete"
      ? "screens.system.lastPassIncomplete"
      : fact.lastOutcome === "warned" ? "screens.system.lastPassWarned" : "screens.system.lastPass";
  return i18next.t(key, { when });
}

/**
 * A scheduled job's name: its run's name, as the runs list it, for the command the server says
 * its passes are recorded under; the two index jobs, which record one command, add their mode.
 *
 * @param fact The job.
 * @returns The name.
 */
function jobName(fact: SchedulerFact): string {
  const mode = i18next.t(`screens.system.jobMode.${fact.id}`, { defaultValue: "" });
  const name = commandName(fact.command);
  return mode === "" ? name : `${name} · ${mode}`;
}

/** What a job's pill says when its last pass did not go well, by how it ended. */
const LAST_PASS_PILL: Readonly<Record<string, { words: string; tone: string }>> = {
  error: { words: "screens.system.schedulerFailed", tone: "alert" },
  killed: { words: "screens.system.schedulerFailed", tone: "alert" },
  incomplete: { words: "screens.system.schedulerIncomplete", tone: "warning" },
  warned: { words: "screens.system.schedulerWarned", tone: "warning" },
};

/**
 * One scheduled job's row: its name, its state, its cadence and its last pass. A job that is off
 * reads « disabled » with the switch that stopped it, and promises no hours.
 *
 * @param fact The job.
 * @param now The moment a late job's age is read at, in milliseconds.
 * @param sources The recommendation sources as last read, or undefined while nobody can tell.
 * @returns The row.
 */
export function schedulerRow(
  fact: SchedulerFact, now: number = Date.now(), sources?: readonly RecommendationSource[],
): FactRow {
  const label = jobName(fact);
  if (!fact.enabled) {
    const cause = i18next.t(`screens.system.schedulerOffBy.${fact.offBy ?? "job"}`);
    return {
      label,
      value: i18next.t("states.disabled"),
      tone: "neutral",
      secondaryLine: `${cause} · ${lastPass(fact, now, sources)}`,
    };
  }
  // A JOB ON TIME WHOSE LAST PASS FAILED IS NOT FINE: the pill said punctuality alone, green over a failure the
  // grey line carried. The failure takes the pill, and the punctuality goes to the line. A late job is late first.
  const ended = fact.state === "on_time" ? LAST_PASS_PILL[fact.lastOutcome ?? ""] : undefined;
  if (ended !== undefined) {
    return {
      label,
      value: i18next.t(ended.words),
      tone: ended.tone,
      secondaryLine: `${scheduleInWords(fact.cron)} · ${i18next.t(`states.${fact.state}`)} · ${lastPass(fact, now, sources)}`,
    };
  }
  return {
    label,
    value: i18next.t(`states.${fact.state}`),
    tone: factTone(fact),
    secondaryLine: `${scheduleInWords(fact.cron)} · ${lastPass(fact, now, sources)}`,
  };
}

/**
 * The failed passages' row: how many runs failed out of how many, and the latest one.
 *
 * A FAILED PASSAGE, NOT « AN ERROR OF THE CODE » (preprod reading of 2026-12-26): the tally counts every run that
 * ended in failure, a refused configuration and a health check's findings as much as a crash, and its words fit
 * them all.
 *
 * @param errors The tally.
 * @returns The one row, in a list.
 */
export function errorRows(errors: Schemas["CodeErrors"]): FactRow[] {
  const latest = errors.latest;
  if (latest === null) {
    return [{
      label: i18next.t("screens.system.errorsRaisedNone"),
      value: i18next.t("states.none"),
      tone: "success",
      secondaryLine: i18next.t("screens.system.errorsNone", { over: errors.outOf }),
    }];
  }
  const step = latest.step === null ? "" : i18next.t(`screens.run.step.${latest.step}`, { defaultValue: "" });
  const what = [
    latest.command === null
      ? null
      : commandName(latest.command),
    latest.dryRun ? i18next.t("screens.run.dryRun") : null,
    // A COMMAND'S STEP IS ITS OWN ARGUMENT LINE: with no word for it, no step is named, as in the history.
    step === "" ? null : i18next.t("screens.system.errorStep", { step }),
    // THE FAILURE'S OWN CAUSE, in short words; a code with none is no word to print — a failed step then says it
    // crashed, and anything else names its command alone.
    latest.code === null
      ? null
      : i18next.t(`screens.system.errorCode.${latest.code}`, {
        defaultValue: step === "" ? "" : i18next.t("screens.system.errorCode.step_error"),
      }),
  ].filter(Boolean).join(", ");
  return [{
    label: i18next.t("screens.system.errorsRaised"),
    value: i18next.t("screens.system.errorsValue"),
    tone: "alert",
    // THE ROW LEADS WHERE THE FAILURE IS SAID: the one failed passage, or the list of them.
    target: errors.total === 1 ? { run: latest.runUid } : { "failed-runs": String(errors.total) },
    secondaryLine: i18next.t("screens.system.errorsDetail", {
      count: errors.total,
      total: errors.total,
      over: errors.outOf,
      // THE LATEST ERROR IS DATED BY ITS RUN'S END, and says so, as the history's rows do.
      last: i18next.t("screens.system.runEnd", { when: momentOf(latest.at) }),
      what,
    }),
  }];
}

/**
 * Who holds the pipeline's lock, as its row says it.
 *
 * @param lock The lock.
 * @returns The line, or none for a free lock.
 */
export function lockHolderLine(lock: Schemas["LockState"]): string | undefined {
  if (!lock.held || lock.holder === null) return undefined;
  if (lock.holder === "maintenance" && lock.command !== null) {
    return i18next.t("screens.system.lockHeldByCommand", { command: commandName(lock.command) });
  }
  return i18next.t(`screens.system.lockHolder.${lock.holder}`);
}

/**
 * The row of a pipeline lock whose process is gone.
 *
 * @returns The row.
 */
export const staleLockRow = (): FactRow => ({
  label: i18next.t("screens.system.pipelineLock"),
  value: i18next.t("screens.system.lockStale"),
  tone: "alert",
  secondaryLine: i18next.t("screens.system.lockStaleLine"),
});

/**
 * Whether anything can be deleted, and what is missing when nothing can: a store put back from a backup waits for the
 * torrent client to be read, and « refused » alone names neither the disk nor what the client lacks.
 *
 * @param held Why every deletion is refused, as the server answers it.
 * @returns The row.
 */
export function deletionsRow(held: Schemas["Locks"]["deletionsHeld"]): FactRow {
  const label = i18next.t("screens.system.deletions");
  if (!held) return { label, value: i18next.t("screens.system.deletionsPossible"), tone: "success" };
  return {
    label,
    value: i18next.t("screens.system.deletionsHeld"),
    tone: "warning",
    secondaryLine: i18next.t(`screens.system.deletionsHeldBy.${held.cause}`, {
      disk: held.disk === null ? "" : diskName(held.disk), owed: held.owed ?? 0, present: held.present ?? 0,
    }),
  };
}

/**
 * The row that counts what a crash left behind.
 *
 * @param sweep The sweep, which says nothing of its entries before it has finished.
 * @returns The row.
 */
export function leftoversRow(sweep: Schemas["Locks"]["sweep"]): FactRow {
  const label = i18next.t("screens.system.tmpOrphans");
  if (sweep.status === "pending") return { label, value: i18next.t("screens.system.orphansCounting"), tone: "info" };
  const count = sweep.orphans.length;
  return count === 0
    ? { label, value: i18next.t("screens.system.orphansNone"), tone: "success" }
    : { label, value: i18next.t("screens.system.orphansFound", { count }), tone: "warning" };
}

/**
 * The one row of a section whose read failed.
 *
 * @param section The section.
 * @returns The row.
 */
export const unavailableRow = (section: string): FactRow => ({
  label: i18next.t("screens.system.unavailableLabel"),
  tone: "alert",
  value: i18next.t("screens.system.unavailable"),
  secondaryLine: i18next.t(`screens.system.unavailableLine.${section}`),
});
