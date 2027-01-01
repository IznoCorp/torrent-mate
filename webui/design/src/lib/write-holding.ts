// Which writes a network that does not answer may keep, and which must leave now or not at all.
//
// ONE TABLE, IN ONE MODULE (product-intent § 1; the operator's ruling on the held deletes). Every
// write operation of the contract is declared here, by its operationId, as HELD or NEVER HELD.
// `send()` reads it; no call site passes a flag by hand.
//
// WHY THE DEFAULT IS NOT « HELD ». The outbox keeps a write that got no answer and sends it again
// at the next boot, on `online` and on every reconnection, with no age limit and no confirmation.
// For a toggle that is the point of an outbox. For a write that DESTROYS — a file, a torrent, a
// library entry, a staged media, an account, a role, a session, or a journey that discards something —
// it is a delete tapped with no answer and carried out days later. Such a write leaves now or not
// at all: with no answer the gesture says it was not sent, the screen rolls back, and the reader
// does it again when the network is back.
//
// A NEW OPERATION CANNOT BE HELD BY OMISSION: `write-holding.test.ts` reads `contract/openapi.json`
// and fails for a write operation this table does not declare, and for a DELETE declared held
// without the reason it gives. An address no entry matches is NEVER HELD — what is not recognised is
// not kept.
import { SERVER_BASE } from "./server-base";

/** Whether a network that does not answer may keep the write to send it later. */
export type Holding = "held" | "never";

/** One write operation of the contract. */
export type WriteOperation = {
  /** The method, upper case. */
  method: "POST" | "PUT" | "PATCH" | "DELETE";
  /** The contract's path template, under its base. */
  template: string;
  /** Held, never held, or decided by what the write carries. */
  holding: Holding | ((body: unknown) => Holding);
  /**
   * What the gesture is called to the reader, as the key of a `fr.json` string that exists: what is
   * said when a held one is found at boot and dropped. Required of a never-held operation `send()`
   * carries — which a door is not.
   */
  gesture?: string | ((body: unknown) => string);
  /** A never-held operation `send()` does not carry: a door, a password or a read, kept by nothing. */
  door?: true;
  /** Why a DELETE — which destroys by default — may be held. Required of it. */
  why?: string;
  /**
   * What the write settles, as a template of its own path's parameters. Two writes that settle the same thing leave
   * in the order they were made: one that overtook the other would be undone by it.
   */
  settles?: string;
  /** Whether a later write of the same address says all an earlier one said: the two are one, the last value kept. */
  replaces?: true;
  /**
   * Whether its end is said even when the page that sent it is loaded again or left before the answer: kept on the
   * device from the tap, it is asked again under the same key by the next page, which is told the first answer.
   */
  saidAfterReload?: true;
};

const FOLLOW = "/acquisition/followed/{followedId}";
const SEASON_ASIDE = "/acquisition/followed/{followedId}/seasons/{season}/set-aside";
const REJECTION = "/acquisition/suggestions/{suggestionId}/rejection";
const EXCLUSIONS = "/torrents/{infoHash}/cross-seed/exclusions";
const RECLASSIFY = "/staging/media/{mediaId}/reclassify";
const DECISION = "/decisions/{decisionId}";
const PIPELINE = "/pipeline";

/** Every write operation of the contract, by its operationId. */
type Declared = Record<string, WriteOperation>;

/**
 * The reader's own run of a command is a real one unless it says it is a trial.
 *
 * @param body What the write carries.
 * @returns Held for the blank run, never held for any other.
 */
function blankRunOnly(body: unknown): Holding {
  return (body as { dryRun?: unknown } | undefined)?.dryRun === true ? "held" : "never";
}

/**
 * A secret's write names its gesture by what it carries: an empty value clears the key.
 *
 * @param body What the write carries, `{ [key]: value }`.
 * @returns The key of the removal's name for an empty value, else of the replacement's.
 */
function secretGesture(body: unknown): string {
  const values = Object.values((body ?? {}) as Record<string, unknown>);
  return values.length > 0 && values.every((value) => value === "") ? "panels.secret.removeKey" : "panels.secret.replace";
}

/**
 * An exclusion of one tracker removes nothing; an exclusion of the whole title cuts every running pair.
 *
 * @param body What the write carries.
 * @returns Held only for an exclusion that names a tracker.
 */
function titleExclusionNever(body: unknown): Holding {
  return typeof (body as { tracker?: unknown } | undefined)?.tracker === "string" ? "held" : "never";
}

export const WRITE_HOLDING: Readonly<Declared> = {
  // ── NEVER HELD: destroys something, or ends a journey that discards something ──────────────────
  deleteLibraryItems: {
    method: "DELETE", template: "/library/items", holding: "never", gesture: "screens.media.delete",
  },
  // THE ONLY COPY OFTEN: what the quarantine holds is on the machine and nowhere else.
  deleteQuarantined: {
    method: "DELETE", template: "/staging/quarantine", holding: "never", gesture: "screens.maintenance.quarantine.confirm.act",
  },
  removeDownload: {
    method: "DELETE", template: "/acquisition/downloads/{infoHash}", holding: "never",
    gesture: "screens.torrents.remove",
  },
  // THE HELD COPY IS REPLACED at the filing: a replay days later would replace a film the reader kept since.
  askReplacement: {
    method: "POST", template: "/acquisition/replacements", holding: "never", gesture: "verbs.replacement.replace",
  },
  // A RULE'S ACTS LEAVE NOW OR NOT AT ALL: an ask, or a rule allowed to ask by itself, replayed days later would
  // download what nobody waits for any more.
  // THE READER'S DECK MOVES UNDER THEIR OWN GESTURE OR NOT AT ALL: replayed later, it would reorder what they read.
  showOtherSuggestions: {
    method: "POST", template: "/acquisition/suggestions/others", holding: "never", gesture: "discover.others",
  },
  createFollowRule: { method: "POST", template: "/acquisition/rules", holding: "never", gesture: "screens.rules.create.go" },
  updateFollowRule: {
    method: "PATCH", template: "/acquisition/rules/{ruleId}", holding: "never", gesture: "screens.rules.settings",
  },
  deleteFollowRule: { method: "DELETE", template: "/acquisition/rules/{ruleId}", holding: "never", gesture: "screens.rules.delete" },
  requestRuleMatches: {
    method: "POST", template: "/acquisition/rules/{ruleId}/requests", holding: "never", gesture: "screens.rules.request",
  },
  refuseRuleMatch: {
    method: "POST", template: "/acquisition/rules/{ruleId}/matches/{matchId}/refusal", holding: "never",
    gesture: "screens.rules.refuse",
  },
  undoRuleMatchRefusal: {
    method: "DELETE", template: "/acquisition/rules/{ruleId}/matches/{matchId}/refusal", holding: "never",
    gesture: "screens.rules.proposeAgain",
  },
  deleteStagedMedia: {
    method: "DELETE", template: "/staging/media/{mediaId}", holding: "never", gesture: "panels.follow.deleteStaged",
  },
  discardStagedMedia: {
    method: "POST", template: "/staging/media/{mediaId}/discard", holding: "never", gesture: "panels.follow.abandon",
  },
  abandonJourney: {
    method: "POST", template: "/acquisition/journeys/{journeyId}/abandon", holding: "never",
    gesture: "panels.follow.abandon",
  },
  // A REPLAY LATER would take back an act that has run since, and say it was cancelled.
  cancelQueuedAct: { method: "DELETE", template: "/acts/{uid}", holding: "never", gesture: "acts.cancel" },
  // A REPLAY DAYS LATER would remove the role from accounts re-assigned to it since.
  deleteRole: {
    method: "DELETE", template: "/roles/{roleId}", holding: "never", gesture: "screens.accounts.roleDelete.act",
  },
  // A REPLAY DAYS LATER would delete, or send to identification, a folder decided on another state.
  keepLibraryFolder: {
    method: "POST", template: "/library/duplicates/keep", holding: "never", gesture: "screens.library.sameId.keep",
  },
  reidentifyLibraryFolder: {
    method: "POST", template: "/library/duplicates/reidentify", holding: "never", gesture: "screens.library.sameId.another",
  },
  // KEPT AS A DECISION'S CHOICE IS, through its undo and an outage: it carries the state its files were shown in, and
  // the server refuses it once one of them changed.
  // A COMMAND REPLAYED LATER would act on whatever the television plays then.
  commandRemote: {
    method: "POST", template: "/remote/devices/{deviceId}/commands", holding: "never", gesture: "screens.playback.command",
  },
  playOnDevice: {
    method: "POST", template: "/remote/devices/{deviceId}/play", holding: "never", gesture: "screens.playback.play",
  },
  changeRemoteQueue: {
    method: "POST", template: "/remote/devices/{deviceId}/queue", holding: "never", gesture: "screens.playback.queue",
  },
  stopPlayback: {
    method: "POST", template: "/playback/now/{playId}/stop", holding: "never", gesture: "screens.playback.stop",
  },
  correctFolderIdentity: { method: "POST", template: "/library/identity", holding: "held" },
  // A REPLAY DAYS LATER would exchange images of a folder a person looks at with others.
  returnQuarantined: {
    method: "POST", template: "/staging/quarantine/return", holding: "never",
    gesture: "screens.maintenance.quarantine.returnConfirm.act",
  },
  // A REPLAY DAYS LATER would rename a file on names confirmed for another state, or answer for files seen no more.
  correctEpisode: {
    method: "POST", template: "/library/off-catalogue/{fileId}/correct", holding: "never",
    gesture: "screens.maintenance.offCatalogue.form.act",
  },
  undoEpisodeCorrection: {
    method: "POST", template: "/library/off-catalogue/corrections/{correctionId}/undo", holding: "never",
    gesture: "screens.maintenance.offCatalogue.undo",
  },
  dismissEpisodeCorrection: {
    method: "POST", template: "/library/off-catalogue/corrections/{correctionId}/dismiss", holding: "never",
    gesture: "screens.maintenance.offCatalogue.dismiss.act",
  },
  acceptOffCatalogue: {
    method: "POST", template: "/library/off-catalogue/accept", holding: "never", gesture: "screens.maintenance.offCatalogue.right",
  },
  // A REPLAY DAYS LATER would delete an account its Admin kept since.
  deleteAccount: {
    method: "DELETE", template: "/accounts/{accountId}", holding: "never", gesture: "screens.accounts.accountDelete.act",
  },
  // THE AUDITOR'S RULING (row 764): REMOVES THE PAIR'S OWN CLIENT ENTRY (a torrent, without its files),
  // and excludes the pair in the same call.
  cutCrossSeed: {
    method: "POST", template: "/torrents/{infoHash}/cross-seed/{tracker}/cut", holding: "never",
    gesture: "screens.crossSeed.panel.cut",
  },
  // THE EXCLUSION OF A WHOLE TITLE (`tracker: null`) cuts every running pair, as `cutCrossSeed` does: a
  // torrent removed, so never held. An exclusion WITH a tracker removes nothing — it only keeps the
  // engine's next pass away from the pair — and is held as before. Anything that does not name a
  // tracker as a string is read as the title's.
  writeCrossSeedExclusion: {
    method: "PUT", template: "/torrents/{infoHash}/cross-seed/exclusions", holding: titleExclusionNever, settles: EXCLUSIONS,
    gesture: "verbs.crossSeed.titleConfirm",
  },

  // ── NEVER HELD: leaves now or not at all for its own reason (K7-G7, the maintenance run) ───────
  // A REAL RUN deletes hours later, on a confirmation and a trial nobody looks at any more; only the
  // blank run, which moves nothing, may wait for the network.
  runMaintenanceAction: {
    method: "POST", template: "/maintenance/actions/{actionId}/run", holding: blankRunOnly,
    gesture: "panels.maintenance.runForReal",
  },
  // A PUBLICATION'S GESTURE: sent and left without an answer, its outcome is unknown, and said so.
  uploadCrossSeed: {
    method: "POST", template: "/torrents/{infoHash}/cross-seed/{tracker}/upload", holding: "never",
    gesture: "screens.crossSeed.panel.upload",
  },
  settleCrossSeedUpload: {
    method: "PUT", template: "/torrents/{infoHash}/cross-seed/{tracker}/upload/outcome", holding: "never",
    gesture: "screens.crossSeed.panel.unansweredFamily",
  },
  discardCrossSeedDraft: {
    method: "DELETE", template: "/torrents/{infoHash}/cross-seed/{tracker}/upload/draft", holding: "never",
    gesture: "screens.crossSeed.panel.draftDiscard",
  },

  // ── NEVER HELD: not sent by `send()` at all — a door, a secret or a read, which keep nothing ───
  // `postJson` (the doors), `sendNow` (a password, a language) and `readByPost` hold nothing back, and
  // a password stored in the outbox would be a password at rest. Declared so that none is held by
  // default if it ever passes through `send()`.
  signIn: { method: "POST", template: "/auth/login", holding: "never", door: true },
  signOut: { method: "POST", template: "/auth/logout", holding: "never", door: true },
  signInWithPlex: { method: "POST", template: "/auth/plex", holding: "never", door: true },
  startPlexSignIn: { method: "POST", template: "/auth/plex/start", holding: "never", door: true },
  changeOwnPassword: { method: "PUT", template: "/auth/password", holding: "never", door: true },
  setOwnLanguage: { method: "PUT", template: "/auth/language", holding: "never", door: true },
  createAccount: { method: "POST", template: "/accounts", holding: "never", door: true },
  resetAccountPassword: {
    method: "POST", template: "/accounts/{accountId}/password", holding: "never", door: true,
  },
  previewRanking: {
    method: "POST", template: "/acquisition/ranking/preview", holding: "never", door: true,
  },
  unregisterPushDevice: {
    method: "DELETE", template: "/notifications/devices/{token}", holding: "never", door: true,
  },

  // ── HELD: a network that does not answer may keep it, and it is sent when the network is back ──
  // THE UNFOLLOW, read on the server (`personalscraper/app/acquisition/follows.py`, `remove`, :419-459;
  // the route `http_v1/routes/acquisition.py:211-239`): the caller leaves the follow, and the last
  // requester leaving soft-removes it — `removed_at` is set; the row, its history and its open wanted
  // rows are KEPT (:420-427), and `restoreFollow` brings it back as it was. No file, no torrent, no
  // library entry, no staged media goes: held as before.
  deleteFollow: {
    method: "DELETE", template: "/acquisition/followed/{followedId}", holding: "held", settles: FOLLOW,
    why: "Soft removal of a follow: the row and its history are kept, `restoreFollow` puts it back; no file, torrent or library entry goes.",
  },
  // « REPRENDRE » deletes the marks of a season's set-aside episodes and nothing else.
  resumeSeason: {
    method: "DELETE", template: "/acquisition/followed/{followedId}/seasons/{season}/set-aside", holding: "held", settles: SEASON_ASIDE,
    why: "Deletes the marks of the episodes set aside in one season: the follow asks for them again; nothing is destroyed.",
  },
  // « ANNULER » on a rejected suggestion removes the account's own rejection mark and nothing else.
  undoSuggestionRejection: {
    method: "DELETE", template: "/acquisition/suggestions/{suggestionId}/rejection", holding: "held", settles: REJECTION,
    why: "Removes the account's own rejection mark; the card is back in its deck, nothing is destroyed.",
  },
  // THE INVERSE OF A RECLASSIFICATION: the folder returns to where it stood.
  restoreReclassifiedMedia: {
    method: "DELETE", template: "/staging/media/{mediaId}/reclassify", holding: "held", settles: RECLASSIFY,
    why: "An undo: the folder returns to the staging area where it stood; nothing is destroyed.",
  },
  // « never destructive, so never confirmed » (the contract's own words).
  undoCrossSeedExclusion: {
    method: "DELETE", template: "/torrents/{infoHash}/cross-seed/exclusions", holding: "held", settles: EXCLUSIONS,
    why: "Lifts an exclusion, which is never destructive: the pair or the title is searchable again.",
  },

  // THE OPERATOR'S MAQUETTE HOLDS THESE TWO, and they destroy nothing that cannot be restored: a session
  // ended loses no file and no media (the account signs in again), and an account's access cut
  // protects, and is given back by the same operation.
  revokeOwnSession: {
    method: "DELETE", template: "/auth/sessions/{sessionId}", holding: "held",
    why: "Ends one session: no file and no media is lost and the owner signs in again; held, as the validated maquette draws it.",
  },
  setAccountAccess: {
    method: "PUT", template: "/accounts/{accountId}/access", holding: "held", settles: "/accounts/{accountId}/access", replaces: true,
    saidAfterReload: true,
    why: "Cuts or restores an account's sign-in: it protects and destroys nothing that cannot be restored by the same operation.",
  },
  updateNotificationPreference: { method: "PUT", template: "/notifications/preferences/{type}", holding: "held", settles: "/notifications/preferences/{type}", replaces: true },
  registerPushDevice: { method: "POST", template: "/notifications/devices", holding: "held" },
  markNoticesRead: { method: "POST", template: "/notices/read", holding: "held" },
  rescrapeMedia: { method: "POST", template: "/media/{provider}/{providerId}/rescrape", holding: "held" },
  createFollow: { method: "POST", template: "/acquisition/followed", holding: "held" },
  updateFollow: { method: "PATCH", template: "/acquisition/followed/{followedId}", holding: "held", settles: FOLLOW, replaces: true },
  restoreFollow: { method: "POST", template: "/acquisition/followed/{followedId}/restore", holding: "held", settles: FOLLOW },
  searchForFollow: { method: "POST", template: "/acquisition/followed/{followedId}/search", holding: "held" },
  grabSeasonForFollow: {
    method: "POST", template: "/acquisition/follows/{followedId}/seasons/{season}/grab", holding: "held",
  },
  takeSeasonEpisodes: {
    method: "POST", template: "/acquisition/follows/{followedId}/seasons/{season}/episodes", holding: "held",
  },
  grabForFollow: { method: "POST", template: "/acquisition/followed/{followedId}/grab", holding: "held" },
  // « NE PLUS ATTENDRE CET ÉPISODE » writes a mark and closes requests that hold nothing to file; no file, no
  // torrent goes, and `resumeSeason` takes the mark back: held like the unfollow it is the episode's twin of.
  setEpisodeAside: {
    method: "POST", template: "/acquisition/followed/{followedId}/seasons/{season}/set-aside", holding: "held", settles: SEASON_ASIDE,
  },
  rejectSuggestion: { method: "POST", template: "/acquisition/suggestions/{suggestionId}/rejection", holding: "held", settles: REJECTION },
  runDetection: { method: "POST", template: "/acquisition/detect", holding: "held" },
  requeueJourney: { method: "POST", template: "/acquisition/journeys/{journeyId}/requeue", holding: "held" },
  setJourneyYear: { method: "POST", template: "/acquisition/journeys/{journeyId}/year", holding: "held" },
  answerJourneyAudio: { method: "POST", template: "/acquisition/journeys/{journeyId}/audio", holding: "held" },
  rescrapeJourney: { method: "POST", template: "/acquisition/journeys/{journeyId}/rescrape", holding: "held" },
  continueStagedMedia: { method: "POST", template: "/staging/media/{mediaId}/continue", holding: "held" },
  runPipeline: { method: "POST", template: "/pipeline/run", holding: "held" },
  pausePipeline: { method: "POST", template: "/pipeline/pause", holding: "held", settles: PIPELINE },
  resumePipeline: { method: "POST", template: "/pipeline/resume", holding: "held", settles: PIPELINE },
  // A KILL REPLAYED AT A LATER BOOT kills whatever run is THEN running, not the one the reader meant. No
  // gesture of the interface sends it today, so no `fr.json` string names it: were one dropped at a boot,
  // the notice would name it by its address.
  killPipeline: { method: "POST", template: "/pipeline/kill", holding: "never" },
  resolveDecision: { method: "POST", template: "/decisions/{decisionId}/resolve", holding: "held", settles: DECISION },
  dismissDecision: { method: "POST", template: "/decisions/{decisionId}/dismiss", holding: "held", settles: DECISION },
  searchForDecision: { method: "POST", template: "/decisions/{decisionId}/search", holding: "held" },
  // A SECRET DOES NOT SIT IN BROWSER STORAGE: a held envelope keeps the values (API keys, tokens) in the
  // outbox's IndexedDB until it departs, and a 401 keeps it there across sign-ins. Like the password doors.
  updateSecrets: { method: "PUT", template: "/config/secrets", holding: "never", gesture: secretGesture },
  updateConfigurationFile: { method: "PUT", template: "/config/files/{name}", holding: "held", saidAfterReload: true },
  restartWeb: { method: "POST", template: "/config/restart-web", holding: "held" },
  setWatcher: { method: "POST", template: "/pipeline/watcher", holding: "held", settles: "/pipeline/watcher", replaces: true },
  reclassifyStagedMedia: { method: "POST", template: "/staging/media/{mediaId}/reclassify", holding: "held", settles: RECLASSIFY },
  resolvePlexMatch: { method: "POST", template: "/acquisition/journeys/{journeyId}/plex-match", holding: "held" },
  dismissClosure: { method: "POST", template: "/acquisition/journeys/{journeyId}/closure/seen", holding: "held" },
  markBrokenObligationSeen: {
    method: "POST", template: "/trackers/{tracker}/broken-obligations/{infoHash}/seen", holding: "held",
  },
  enqueueForResolution: { method: "POST", template: "/staging/media/{mediaId}/enqueue", holding: "held" },
  reopenDecision: { method: "POST", template: "/decisions/{decisionId}/reopen", holding: "held", settles: DECISION },
  unresolveDecision: { method: "POST", template: "/decisions/{decisionId}/unresolve", holding: "held", settles: DECISION },
  reassignRequester: { method: "POST", template: "/acquisition/requesters/reassign", holding: "held" },
  setAcquisitionProfile: { method: "PUT", template: "/acquisition/followed/{followedId}/profile", holding: "held", settles: "/acquisition/followed/{followedId}/profile", replaces: true },
  setAcquisitionPause: { method: "PUT", template: "/acquisition/followed/{followedId}/pause", holding: "held", settles: FOLLOW, replaces: true },
  updateAccount: { method: "PATCH", template: "/accounts/{accountId}", holding: "held", settles: "/accounts/{accountId}", replaces: true, saidAfterReload: true },
  createRole: { method: "POST", template: "/roles", holding: "held", saidAfterReload: true },
  updateRole: { method: "PATCH", template: "/roles/{roleId}", holding: "held", settles: "/roles/{roleId}", replaces: true, saidAfterReload: true },
  searchCrossSeed: { method: "POST", template: "/torrents/{infoHash}/cross-seed/search", holding: "held" },
  // RWK ON DEMAND: both may start downloads that owe their seeding, so neither is kept to be sent days later.
  runRatioPass: { method: "POST", template: "/trackers/ratio-keeper/pass", holding: "never", gesture: "screens.rwk.searchNow" },
  takeRatioCandidate: {
    method: "POST", template: "/trackers/ratio-keeper/candidates/{candidateId}/take", holding: "never",
    gesture: "screens.rwk.take",
  },
};

/**
 * Tells whether a template names an address.
 *
 * @param template The contract's path template.
 * @param path The address, without its base and its query.
 * @returns How many of the template's segments are parameters, or undefined when it is another address.
 */
function parametersOf(template: string, path: string): number | undefined {
  const wanted = template.split("/");
  const asked = path.split("/");
  if (wanted.length !== asked.length) return undefined;
  let parameters = 0;
  for (let index = 0; index < wanted.length; index += 1) {
    if (wanted[index].startsWith("{") && wanted[index].endsWith("}")) parameters += 1;
    else if (wanted[index] !== asked[index]) return undefined;
  }
  return parameters;
}

/**
 * The write operation an address and a method are.
 *
 * A LITERAL SEGMENT WINS OVER A PARAMETER, as the mock layer's own matching does.
 *
 * @param method The method.
 * @param path The address, its base and its query string included.
 * @returns The operation's id and entry, or undefined for an address the contract does not declare.
 */
export function operationOf(method: string, path: string): { id: string; operation: WriteOperation } | undefined {
  if (!path.startsWith(`${SERVER_BASE}/`)) return undefined;
  const bare = path.slice(SERVER_BASE.length).split("?")[0];
  let best: { id: string; operation: WriteOperation; parameters: number } | undefined;
  for (const [id, operation] of Object.entries(WRITE_HOLDING)) {
    if (operation.method !== method) continue;
    const parameters = parametersOf(operation.template, bare);
    if (parameters !== undefined && (best === undefined || parameters < best.parameters)) {
      best = { id, operation, parameters };
    }
  }
  return best;
}

/**
 * What a write settles, as an address: two writes that answer the same one leave in the order they were made.
 *
 * @param method The method.
 * @param path The address, its base and its query string included.
 * @returns The address settled, or undefined for a write that settles nothing another one does.
 */
export function settledBy(method: string, path: string): string | undefined {
  const operation = operationOf(method, path)?.operation;
  if (operation?.settles === undefined) return undefined;
  const asked = path.slice(SERVER_BASE.length).split("?")[0].split("/");
  return operation.template.split("/").reduce(
    (address, segment, index) => (segment.startsWith("{") ? address.replace(segment, () => asked[index]) : address),
    operation.settles);
}

/**
 * Whether a write says all that an earlier one of the same address said.
 *
 * @param method The method.
 * @param path The address, its base and its query string included.
 * @returns True when the later body stands for both.
 */
export function replacesEarlier(method: string, path: string): boolean {
  return operationOf(method, path)?.operation.replaces === true;
}

/**
 * Whether a write may be kept by a network that does not answer.
 *
 * @param method The method.
 * @param path The address, its base and its query string included.
 * @param body What the write carries, for the operation whose answer depends on it.
 * @returns Held only for an operation the table declares held; never held for any other address.
 */
export function holdingOf(method: string, path: string, body?: unknown): Holding {
  const found = operationOf(method, path);
  if (found === undefined) return "never";
  const { holding } = found.operation;
  return typeof holding === "function" ? holding(body) : holding;
}

/**
 * What the reader calls the gesture a write is, for saying one was not sent.
 *
 * @param method The method.
 * @param path The address.
 * @param body What the write carries, for the gesture that is named by it.
 * @returns The `fr.json` key of the gesture's name, or undefined for an address no operation names.
 */
export function gestureOf(method: string, path: string, body?: unknown): string | undefined {
  const gesture = operationOf(method, path)?.operation.gesture;
  return typeof gesture === "function" ? gesture(body) : gesture;
}
