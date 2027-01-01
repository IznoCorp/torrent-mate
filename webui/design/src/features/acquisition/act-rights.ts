// WHICH RIGHT EACH ACT OF AN ACQUISITION ASKS FOR — the offer side of § 17, for
// every act a card's foot or a panel carries.
//
// An act is known by the `data-*` verb its target names (`lib/verbs` answers
// them), so one table keyed by that verb gates the panel's actions and the
// card's feet alike: an act the account may not exercise is ABSENT — not
// greyed, not present-and-refused (§ 17 point 1). `own` adds « on an
// acquisition the account asked for » (§ 17's own tunnel, F27): a role that
// sees everyone's reads the others' cards, it does not act on them.
import type { Right, Rights } from "../../lib/rights";
import { isOwn } from "../../lib/rights";
import { followsIt, type Named } from "../../lib/co-followers";
import type { MediumCardFoot } from "./card-markup";
import { sharedQueryClient } from "../../lib/query-client";
import i18next from "i18next";
import { icons } from "../../lib/shell-doors";
import { FOLLOW_KEY } from "../../lib/act-ids";
import { followKeyOf, isOfMedium } from "../../lib/follow-key";
import type { MediaKind } from "../../lib/held-identity";
import type { Action } from "../../ui/panel/contract";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/**
 * What one verb asks for. `sole` adds « and nobody else asked for it »: an act on
 * the WHOLE acquisition, which a co-requester may not take for the others
 * (round 10 Q6) — `acquisition.pilot.any` lifts it, as it lifts `own`. `asker` is an act on the account's OWN ask,
 * which nothing lifts: whoever does not follow it has no pause of its own there, and no follow to leave.
 */
type Asked = { /** One of these; empty, none is asked. */ rights: readonly Right[]; own?: true; sole?: true; asker?: true };

// Piloting a tunnel: one's own acquisition, or any.
const PILOT: Asked = { rights: ["acquisition.pilot.own", "acquisition.pilot.any"], own: true };
// Deciding for the pipeline: staging, decisions, Plex matches.
const PIPELINE: Asked = { rights: ["pipeline.control"] };
// Managing one's own follow.
const FOLLOW: Asked = { rights: ["acquisition.follow"], own: true };

/** Every act of an acquisition's card or panel, by its verb. Unlisted verbs — a sheet, a journey — are reads. */
const ACTS: Readonly<Record<string, Asked>> = {
  "plex-confirm": PIPELINE,
  "plex-correct": PIPELINE,
  "plex-abandon": PIPELINE,
  "lost-abandon": PIPELINE,
  resolution: PIPELINE,
  "decision-correct": PIPELINE,
  "library-correct": PIPELINE,
  "library-identify": PIPELINE,
  "journey-abandon": PIPELINE,
  "staging-delete": PIPELINE,
  "journey-requeue": PILOT,
  "journey-year": PILOT,
  "audio-keep": PILOT,
  "audio-replace": PILOT,
  "audio-leave": PILOT,
  // ONE MARK FOR EVERYBODY (operator, 2026-12-30), so it is offered to whom the closure is about: who asked for the
  // medium, and who pilots every acquisition. An account that only reads the others' settles nothing of theirs.
  "closure-seen": { rights: [], own: true },
  "journey-rescrape": PILOT,
  take: PILOT,
  sheetprim: PILOT,
  releases: PILOT,
  complete: { rights: ["acquisition.request"] },
  follow: { rights: ["acquisition.request"] },
  profile: { rights: ["acquisition.quality.own"], own: true },
  "pause-own": { rights: ["acquisition.pause.own"], own: true, asker: true },
  "search-again": PILOT,
  // THE GENERIC PAUSE STOPS THE FOLLOW FOR EVERY REQUESTER, so a co-requester is
  // offered its own pause instead (`pause-own`); « Retirer » takes the caller
  // off the requesters, which is its own to do.
  pause: { ...FOLLOW, sole: true },
  remove: { ...FOLLOW, asker: true },
  // « ABANDONNER LA DEMANDE » LEAVES A ONE-OFF REQUEST (the follow's leave, `acquisition.follow`): the server refuses any
  // caller who did not ask for it, a pilot of every acquisition included — `request-drop.ts` draws it for its asker.
  "request-drop": { rights: ["acquisition.follow"] },
  // « NE PLUS ATTENDRE CET ÉPISODE » acts on ONE acquisition: piloting, on one's own follow or on every one.
  "episode-set-aside": PILOT,
  // « PRENDRE LES ÉPISODES » of a season with no pack: whoever may ask the season.
  "season-episodes": PILOT,
  rescrape: { rights: ["library.rescrape"] },
  // A SETTING'S PANEL, where a cost limit refused every release: read by whoever may read Réglages.
  "open-setting": { rights: ["configuration.view"] },
  del: { rights: ["library.delete"] },
};

/**
 * Whether the account is offered one act on one acquisition.
 *
 * @param verb The act's verb — its target's first key, `data-` prefix dropped.
 * @param subject The acquisition, with its requesters when it has any.
 * @param rights What the account may do.
 * @returns True when the verb asks for nothing, or for a right the account
 *     holds — on its own acquisition where the verb asks that too.
 */
export function actOffered(verb: string, subject: { requesters?: readonly { id: string }[] }, rights: Rights): boolean {
  const asked = ACTS[verb.replace(/^data-/, "")];
  if (asked === undefined) return true;
  if (asked.rights.length > 0 && !rights.holdsAny(asked.rights)) return false;
  if (asked.own === true && !isOwn(subject, rights)) return false;
  if (asked.asker === true && !followsIt(subject as { requesters?: readonly Named[] }, rights)) return false;
  return asked.sole !== true || rights.holds("acquisition.pilot.any")
    || (subject.requesters ?? []).every((one) => one.id === rights.id);
}

/**
 * The door to the quality profile a medium would be added with: offered to who may both add it and choose its quality.
 *
 * @param medium The medium offered.
 * @param rights What the account may do.
 * @returns The panel's action, or null where it may not, or where nothing identifies the medium.
 */
export function profileDoor(
  medium: { title: string; kind: string; ids?: Record<string, number | string> | null }, rights: Rights,
): Action | null {
  const key = followKeyOf(medium);
  if (key === null || !rights.holds("acquisition.request") || !rights.holds("acquisition.quality.own")) return null;
  return {
    text: i18next.t("panels.add.chooseProfile"), icone: icons.sort,
    target: { profile: medium.title, [FOLLOW_KEY]: key, kind: medium.kind === "movie" ? "movie" : "show" },
  };
}

/**
 * The acts of a list the account is offered, the others left out.
 *
 * @param acts The acts, each naming its verb in its target (a panel's) or its
 *     attributes (a card's foot); a null is kept in place, as the panel accepts.
 * @param subject The acquisition they act on.
 * @param rights What the account may do.
 * @returns The acts offered.
 */
export function offeredActs<Act extends { target?: Record<string, unknown>; attributes?: Record<string, unknown> } | null>(
  acts: Act[],
  subject: { requesters?: readonly { id: string }[] },
  rights: Rights,
): Act[] {
  return acts.filter((act) => {
    if (act === null) return true;
    // THE VERB IS THE FIRST NAME THAT IS NOT A LABEL: a card's foot may lead
    // with its `aria-label`.
    const verb = Object.keys(act.target ?? act.attributes ?? {}).find((name) => !name.startsWith("aria-"));
    return verb === undefined || actOffered(verb, subject, rights);
  });
}

/**
 * A card's foot, keeping only the acts the account is offered.
 *
 * @param feet One foot, several, or none — as `mediumCardMarkup` takes them.
 * @param subject The card.
 * @param rights What the account may do.
 * @returns The feet offered, in the same shape; none when nothing is left.
 */
export function offeredFeet(
  feet: MediumCardFoot | MediumCardFoot[] | undefined,
  subject: { requesters?: readonly { id: string }[] },
  rights: Rights,
): MediumCardFoot | MediumCardFoot[] | undefined {
  if (feet === undefined) return undefined;
  const kept = offeredActs(Array.isArray(feet) ? feet : [feet], subject, rights);
  if (kept.length === 0) return undefined;
  return Array.isArray(feet) ? kept : kept[0];
}

/** What of a held row says its medium. */
type Held = {
  ids?: Record<string, number | string> | null; kind?: string | null;
  requesters?: { id: string; name: string; removed?: boolean }[];
};

/**
 * The acquisition of one medium as the lists held serve it — its requesters, which the acts' rights ask. By the
 * medium's key: a title names none.
 *
 * @param key The medium's key, null where it names no provider.
 * @param kind The medium's kind, null where nothing says it.
 * @returns It, with its requesters, or with none when no list read names it.
 */
export function heldAcquisition(key: string | null, kind: MediaKind | null = null):
  { requesters?: readonly { id: string; name: string; removed?: boolean }[] } {
  const client = sharedQueryClient;
  if (client === undefined) return {};
  // EVERY WORLD'S FOLLOWS: they are cached per world, and a title's requesters
  // are the same in each.
  const follows = client.getQueriesData<Held[]>(
    { queryKey: FOLLOWS_KEY }).flatMap(([, answer]) => answer ?? []);
  const queues = client.getQueriesData<Record<string, Held[]>>(
    { queryKey: QUEUE_KEY }).map(([, answer]) => answer ?? {});
  const rows = [...follows, ...queues.flatMap((queue) => Object.values(queue).flat())];
  return (key === null ? undefined : rows.find((row) => isOfMedium(row, key, kind))) ?? {};
}
