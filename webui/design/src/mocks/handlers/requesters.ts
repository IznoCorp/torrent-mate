// Who asked for each acquisition, and what each of them set on it — the plural
// requesters every follow and every queue card carries (round 9 Q16, F27), and
// each requester's own quality and pause (round 10 Q6).
//
// DECORATED AT THE ANSWER, never written into the seeds: the seeds are the
// owner's real acquisitions, and who else asked is invented (`../identity`).
import {
  heldAccounts,
  moveRequester,
  preferencesOf,
  requestersOf,
  rightsOfAccount,
  signedInId,
  signedInRights,
  type Preference,
} from "../identity";
import { acquisitionStands, followForKey, titlesOfKey } from "../follow-key";
import { refused, type MockRoute } from "../router";
import { mockState } from "../state";
import { oneOffRequest } from "./one-off-drop";
import { POST, GET, PUT, field, route, text } from "./shared";
import type { components } from "../../contract/types";
import type { Right } from "../../lib/rights";

type Schemas = components["schemas"];

// The quality floors, lowest first: the highest a right-holding requester set wins.
const FLOORS = ["any", "720p", "1080p", "2160p"];

/**
 * One setting of the acquisition, as the layer holds it now.
 *
 * @param key Its dotted key.
 * @returns What it holds.
 */
function settingHeld(key: string): unknown {
  return mockState().settings.flatMap((topic) => topic.settings).find((one) => one.key === key)?.raw;
}

const FORBIDDEN = 403;
// The status a paused follow carries — the generic pause's own.
const PAUSED = "disabled";
const MISSING = 404;
const NOT_THEIRS = "the caller is not among this acquisition's requesters";
const NO_SUCH = "no acquisition answers to that key";
const NO_ACCOUNT = "no account carries that id";

/**
 * Adds its requesters to every row that names an acquisition.
 *
 * @param rows Follows or queue cards, each keyed by its title.
 * @returns The same rows, each carrying `requesters`.
 */
export function withRequesters<Row extends { title: string }>(rows: Row[]): (Row & { requesters: Schemas["AccountRef"][] })[] {
  // THE CALLER'S SUBSET, unless its role sees everyone's (§ 17: « par défaut,
  // pas les acquisitions qu'il n'a pas demandées »). A filter on a 200, never a
  // 403: an account with no acquisition right reads an empty list.
  const sees = signedInRights().holds("acquisition.see.others");
  return rows
    .map((row) => ({ ...row, requesters: requestersOf(row.title) }))
    .filter((row) => sees || row.requesters.some((one) => one.id === signedInId()))
    // NAMED NOBODY ELSE: who reads its own alone follows as if it were alone (operator, 2026-12-31).
    .map((row) => (sees ? row : { ...row, requesters: row.requesters.filter((one) => one.id === signedInId()) }));
}

/**
 * The settings in force on one acquisition, from the requesters who may set them.
 *
 * ONLY A REQUESTER WHOSE ROLE HOLDS THE RIGHT COUNTS (round 10 Q6, precised): a
 * setting written before a role lost the right, or seeded for one that never
 * had it, enters neither « the highest wins » nor « every one asked ».
 *
 * @param title The acquisition.
 * @returns The caller's own settings and the ones in force.
 */
function settingsOf(title: string): Pick<Schemas["Follow"], "ownQuality" | "quality" | "ownPaused" | "paused" | "keptGoingBy"> {
  const preferences = preferencesOf(title);
  const sees = signedInRights().holds("acquisition.see.others");
  const asked = requestersOf(title).filter((one) => sees || one.id === signedInId());
  const holders = (right: Right) => asked
    .map((one) => one.id)
    .filter((id) => rightsOfAccount(id).holds(right));
  const choosing = holders("acquisition.quality.own").map((id) => preferences[id]?.quality);
  const floors = choosing.filter((floor): floor is string => typeof floor === "string");
  const highest = floors.sort((left, right) => FLOORS.indexOf(right) - FLOORS.indexOf(left))[0] ?? null;
  // WHO CHOSE NONE COUNTS FOR THE GENERAL PROFILE'S: as high, it is the one that applies.
  const general = floors.length < choosing.length ? FLOORS.indexOf(String(settingHeld("acquire.min_resolution"))) : -1;
  const quality = highest !== null && general >= FLOORS.indexOf(highest) ? null : highest;
  const pausers = holders("acquisition.pause.own");
  const own = preferences[signedInId()] ?? {};
  // WHO ELSE FOLLOWS IT AND HAS NOT PAUSED IT: while there is one, the caller's pause stops nothing.
  const going = pausers.filter((id) => id !== signedInId() && preferences[id]?.paused !== true);
  const keptGoingBy = asked.filter((one) => going.includes(one.id));
  return {
    ...(keptGoingBy.length === 0 ? {} : { keptGoingBy }),
    ownQuality: own.quality ?? null,
    quality,
    ownPaused: own.paused === true,
    paused: pausers.length > 0 && pausers.every((id) => preferences[id]?.paused === true),
  };
}

/**
 * Adds its requesters and its settings to every follow.
 *
 * @param follows The follows.
 * @returns The same follows, decorated.
 */
export function withAcquisitionFacts(follows: Schemas["Follow"][]): Schemas["Follow"][] {
  // PAUSED FOR ALL once every requester holding the right has asked (round 10
  // Q6): the follow stops being looked for, as the generic pause stops it.
  return withRequesters(follows).map((follow) => {
    const settings = settingsOf(follow.title);
    const written = Object.values(preferencesOf(follow.title));
    const excepted = written.some((one) => one.subtitles === true);
    const override = written.find((one) => one.override !== undefined && Object.keys(one.override).length > 0)?.override;
    return { ...follow, ...settings, status: settings.paused ? PAUSED : follow.status,
      ...(excepted ? { subtitlesAccepted: true } : {}), ...(override === undefined ? {} : { profileOverride: override }) };
  });
}

/**
 * Writes the caller's own setting on one of their follows.
 *
 * @param followedId The follow, by its key.
 * @param change The setting written.
 * @returns The follow, decorated, or a refusal.
 */
function setOwn(followedId: string, change: Preference): unknown {
  const follow = followForKey(followedId) ?? oneOffRequest(followedId);
  if (follow === undefined) return refused(MISSING, NO_SUCH);
  // THE EXCEPTION AND THE OVERRIDE ARE THE ACQUISITION'S: who pilots every one settles them too. A floor and a pause
  // are each account's own.
  const pilots = change.quality === undefined && change.paused === undefined && signedInRights().holds("acquisition.pilot.any");
  if (!pilots && !requestersOf(follow.title).some((one) => one.id === signedInId())) return refused(FORBIDDEN, NOT_THEIRS);
  const preferences = preferencesOf(follow.title);
  // THE EXCEPTION IS THE ACQUISITION'S, whoever asked it: withdrawn by one requester, it is withdrawn.
  if (change.subtitles !== undefined) for (const one of Object.values(preferences)) one.subtitles = change.subtitles;
  if (change.override !== undefined) for (const one of Object.values(preferences)) one.override = change.override;
  preferences[signedInId()] = { ...preferences[signedInId()], ...change };
  return withAcquisitionFacts([follow])[0];
}

/**
 * The parts of a profile a body carries: one left out is no change, and is not one emptied.
 *
 * @param chosen The contract's `ChosenProfile`.
 * @returns Them, as this layer keeps them.
 */
function asPreference(chosen: Schemas["ChosenProfile"]): Preference {
  return {
    ...(chosen.floor === undefined ? {} : { quality: chosen.floor }),
    ...(chosen.subtitlesAccepted === undefined ? {} : { subtitles: chosen.subtitlesAccepted }),
    ...(chosen.override === undefined ? {} : { override: chosen.override }),
  };
}

/**
 * Writes what the caller chose of the quality profile while adding a medium, as `createFollow` takes it.
 *
 * @param title The medium, already claimed by the caller.
 * @param chosen The contract's `ChosenProfile`.
 * @param joins Whether others had asked for it: their exception and override stand, the caller's floor is its own.
 */
export function chooseProfile(title: string, chosen: Schemas["ChosenProfile"], joins: boolean): void {
  const preferences = preferencesOf(title);
  const { quality, ...shared } = asPreference(chosen);
  if (!joins) for (const one of Object.values(preferences)) Object.assign(one, shared);
  preferences[signedInId()] = { ...preferences[signedInId()], ...(quality === undefined ? {} : { quality }), ...(joins ? {} : shared) };
}

/** Every route this subject answers. */
export function requesterRoutes(): MockRoute[] {
  return [
    route("reassignRequester", POST, "/acquisition/requesters/reassign", (request) => {
      // THE ACQUISITION IS NAMED BY ITS MEDIUM'S KEY (K3-G4), a follow or a card of the queue.
      // The move is written under every title the medium is drawn with, so a card and a follow
      // of one medium say the same requesters afterwards; the answer is the first that held `from`.
      const [from, to] = [text(request.body, "from"), text(request.body, "to")];
      // EACH REFUSAL SAYS ITS CODE, in the order a server judges them (K3-G16): the target
      // account, then the acquisition, then whether the one moved off had asked for it.
      if (!heldAccounts().some((one) => one.id === to)) return refused(MISSING, NO_ACCOUNT, "account.unknown");
      const key = text(request.body, "acquisition");
      if (!acquisitionStands(text(request.body, "kind"), key)) return refused(MISSING, NO_SUCH, "acquisition.not_found");
      const moved = titlesOfKey(key).map((title) => moveRequester(title, from, to)).find((one) => one !== null);
      return moved === undefined ? refused(FORBIDDEN, NOT_THEIRS, "acquisition.not_requester")
        : { requesters: moved };
    }),
    route("readGeneralProfile", GET, "/acquisition/general-profile", () => ({
      minResolution: settingHeld("acquire.min_resolution"),
      audio: settingHeld("acquire.accepted_audio"),
      sources: settingHeld("acquire.accepted_sources"),
      codecs: settingHeld("acquire.accepted_codecs"),
      preferredSource: settingHeld("acquire.preferred_source"),
      preferredCodec: settingHeld("acquire.preferred_codec"),
    })),
    route("readJoinedProfile", GET, "/acquisition/followed/{followedId}/profile", (request) => {
      const key = request.parameters.followedId;
      const standing = followForKey(key) ?? oneOffRequest(key);
      const none = { joins: false, subtitlesAccepted: false, override: {} };
      if (standing === undefined || requestersOf(standing.title).some((one) => one.id === signedInId())) return none;
      const written = Object.values(preferencesOf(standing.title));
      return { joins: true, subtitlesAccepted: written.some((one) => one.subtitles === true),
        override: written.find((one) => one.override !== undefined)?.override ?? {} };
    }),
    route("setAcquisitionProfile", PUT, "/acquisition/followed/{followedId}/profile", (request) =>
      setOwn(request.parameters.followedId, asPreference(request.body as Schemas["ChosenProfile"]))),
    route("setAcquisitionPause", PUT, "/acquisition/followed/{followedId}/pause", (request) =>
      setOwn(request.parameters.followedId, { paused: field(request.body, "paused") === true })),
  ];
}
