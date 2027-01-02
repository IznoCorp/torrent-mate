// What the quality screen reads and writes: the account's own floor on one acquisition and the floor in force
// (§ 17; round 10 Q6), and the general profile. The screen belongs to the releases feature and
// may import neither the acquisition feature nor the settings one (invariant 7), so both live here.
//
// THE SERVER HOLDS TWO THINGS, and the screen offers no control beyond them: what one acquisition changes in the
// profile, in one write (`setAcquisitionProfile`: the caller's own floor, the VOSTFR exception, the override), and the
// general profile every acquisition starts from (six `acquire.*` settings, written as Réglages writes any other).
import { useCallback, useEffect, useState } from "react";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import i18next from "i18next";

import { followKeyOf, followSegment } from "./follow-key";
import { pendingEdits } from "./pending-edits-door";
import { HELD, heldBody, read, send, useHeldWrites } from "./query-client";
import { failureWords, refusalWords } from "./refusal";
import { useUiState } from "./store-access";
import type { Schemas } from "./contract-schemas";
import { neverHeldWords } from "./unsent-words";
import type { ProfileOverride } from "./profile-override";
import { FOLLOWS_KEY, GENERAL_PROFILE_KEY, SETTINGS_KEY } from "./query-keys";

/** The general profile, as the server serves it. */
export type GeneralProfile = Schemas["GeneralProfile"];

/** The setting each part of the general profile is written in. */
const GENERAL_SETTINGS = {
  minResolution: "acquire.min_resolution",
  audio: "acquire.accepted_audio",
  sources: "acquire.accepted_sources",
  codecs: "acquire.accepted_codecs",
  preferredSource: "acquire.preferred_source",
  preferredCodec: "acquire.preferred_codec",
} as const satisfies { [Part in keyof GeneralProfile]: string };

/** One part of the general profile. */
export type GeneralPart = keyof typeof GENERAL_SETTINGS;

/** The follows of the world on show, as the acquisition feature caches them. */
function useFollows(): Schemas["Follow"][] | undefined {
  return useFollowsQuery().data;
}

/** Their read, whose failure a screen that needs them says. */
function useFollowsQuery() {
  // PER WORLD, under the key the acquisition feature caches them at: the dense
  // world's follows are not the real one's.
  const world = useUiState().scen === "loaded" ? "loaded" : "";
  return useQuery({
    queryKey: [...FOLLOWS_KEY, world],
    queryFn: async () =>
      read<Schemas["Follow"][]>("/api/v1/acquisition/followed", new URLSearchParams(world ? { scenario: world } : {})),
  });
}

/**
 * The follow a screen is about, as the follows' read answers it: by the key the screen's address carries.
 *
 * @param followKey The follow's key (`provider:id`); empty where the address carries none.
 * @returns The follow, or undefined when none answers.
 */
export function useFollowOf(followKey: string): Schemas["Follow"] | undefined {
  return useFollows()?.find((one) => followKeyOf(one) === followKey);
}

/**
 * Whether the follows were read.
 *
 * @returns True once the follows' read answered, whatever it holds.
 */
export function useFollowsRead(): boolean {
  return useFollows() !== undefined;
}

/** The follow a quality screen is about. */
export type FollowAt = {
  /** The follow, or undefined when none answers. */
  follow: Schemas["Follow"] | undefined;
  /** True when what stands there is a season asked once, not a follow: its quality is set on the same page. */
  request?: boolean;
  /** True once the follows were read. */
  read: boolean;
  /** Why they were not, once their read was refused. */
  failure?: unknown;
};

/** A medium's key, as a follow's operations take it: `<provider>:<providerId>`. */
export const FOLLOW_KEY_ADDRESS = /^[a-z]+:[^:\s]+$/;

/**
 * The one-off request of a show, as the server serves it to its quality page: a season asked once is never among the
 * follows. Read under the follows' key, so what moves a follow (an event, a save) reads it again.
 *
 * @param key The show's key, or null where none is asked about.
 * @returns The read; its data is the request alone, or nothing.
 */
export function useRequestOf(key: string | null) {
  const world = useUiState().scen;
  return useQuery({
    queryKey: [...FOLLOWS_KEY, "request", key, world],
    queryFn: async () =>
      read<Schemas["Follow"][]>(
        "/api/v1/acquisition/followed",
        new URLSearchParams(world ? { requestOf: key!, scenario: String(world) } : { requestOf: key! }),
      ),
    enabled: key !== null,
  });
}

/**
 * What an add with a profile would join: the server says it to whoever may add, without saying who asked.
 *
 * @param key The medium's key.
 * @param kind Its kind.
 * @returns The read.
 */
export function useJoinedProfile(key: string, kind: "movie" | "show") {
  return useQuery({
    queryKey: [...FOLLOWS_KEY, "joined", key, kind],
    queryFn: async () => read<Schemas["JoinedProfile"]>(profileAddress(key), new URLSearchParams({ kind })),
  });
}

/**
 * The follow, or the one-off request, a quality screen's address names.
 *
 * THE ADDRESS IS THE MEDIUM'S KEY (`<provider>:<providerId>`), as every operation on a follow takes it. An
 * address that is no key — the default profile, a card no identity names — finds no follow: a title names none.
 *
 * @param subject The address: a follow's key.
 * @param kind The medium's kind, where the address says it: no season of a film is asked once.
 * @returns The follow or the request.
 */
export function useFollowAt(subject: string, kind?: "movie" | "show"): FollowAt {
  const { data: follows, error, isError } = useFollowsQuery();
  const keyed = follows?.find((one) => followKeyOf(one) === subject);
  // NO FOLLOW CARRIES THE KEY: a season asked once may.
  const asked = useRequestOf(
    follows !== undefined && keyed === undefined && kind !== "movie" && FOLLOW_KEY_ADDRESS.test(subject) ? subject : null,
  );
  if (follows === undefined) return { follow: undefined, read: false, ...(isError ? { failure: error } : {}) };
  if (keyed !== undefined) return { follow: keyed, read: true };
  if (asked.fetchStatus !== "idle" && asked.data === undefined) return { follow: undefined, read: false };
  if (asked.data?.[0] !== undefined) return { follow: asked.data[0], request: true, read: true };
  if (asked.isError) return { follow: undefined, read: false, failure: asked.error };
  return { follow: undefined, read: true };
}

/** What a write of the caller's floor came to. */
export type QualitySaved =
  | { kind: "saved"; follow: Schemas["Follow"] }
  | { kind: "held" }
  | { kind: "refused"; words: string };

/** What one save writes of an acquisition's profile. A part left out is left as it is; null clears the floor. */
export type ProfileParts = { floor?: string | null; subtitlesAccepted?: boolean; override?: ProfileOverride };

/** Where one acquisition's profile is written. */
const profileAddress = (key: string) => `/api/v1/acquisition/followed/${followSegment(key)}/profile`;

/**
 * The parts of one acquisition's profile a save made without network still carries.
 *
 * @param key The follow's key.
 * @returns Them, or undefined when none waits.
 */
export const heldProfile = (key: string): Promise<ProfileParts | undefined> => heldBody<ProfileParts>("PUT", profileAddress(key));

/**
 * What a save made without network still carries for one acquisition: the next change is made OVER it, or the override,
 * which is written whole, would take the first save's choices back and say nothing.
 *
 * @param key The follow's key, or null while there is none.
 * @returns The parts that wait, undefined when none does, and what reads them again after a save.
 */
export function useHeldProfile(key: string | null): [ProfileParts | undefined, () => Promise<void>] {
  const waiting = useHeldWrites();
  const [held, setHeld] = useState<ProfileParts>();
  const reread = useCallback(async () => {
    setHeld(key === null ? undefined : await heldProfile(key));
  }, [key]);
  useEffect(() => void reread(), [reread, waiting]);
  return [held, reread];
}

/**
 * Writes what one acquisition changes in the quality profile, never the profile itself, and answers what the server said.
 *
 * ONE WRITE FOR EVERYTHING CHANGED: written one after the other, the first already queued the search the next ones were
 * meant to be read by.
 *
 * @param client The cache the follows are read from again.
 * @param key The follow's key (`<provider>:<providerId>`), never a title.
 * @param parts What changed, and nothing else.
 * @returns The follow as the server answered it, « held » when the outbox keeps the write, or the refusal's words.
 */
export async function saveProfile(client: QueryClient, key: string, parts: ProfileParts): Promise<QualitySaved> {
  return saveOn(client, profileAddress(key), parts);
}

/**
 * Writes one setting of a follow and reads the follows again.
 *
 * @param client The cache the follows are read from again.
 * @param path The setting's address.
 * @param body What is written.
 * @returns The follow as answered, « held », or the refusal's words.
 */
async function saveOn(client: QueryClient, path: string, body: Record<string, unknown>): Promise<QualitySaved> {
  try {
    const answered = await send<Schemas["Follow"]>("PUT", path, body);
    if (answered === HELD) return { kind: "held" };
    await client.refetchQueries({ queryKey: FOLLOWS_KEY });
    return { kind: "saved", follow: answered as Schemas["Follow"] };
  } catch (failure) {
    return { kind: "refused", words: neverHeldWords(failure, "verbs.acquisitionSettings.refused") };
  }
}

/** The general profile as its settings hold it, and the identifier each part's edit is filed under. */
export type GeneralSettings = { value: GeneralProfile; identifiers: Record<GeneralPart, string> };

/**
 * The general profile, read from the settings catalogue by who may write it.
 *
 * @returns Its settings; undefined while the catalogue is unread, null when it serves one of them not or failed.
 */
export function useGeneralSettings(): GeneralSettings | null | undefined {
  const { data, isError } = useQuery({
    queryKey: SETTINGS_KEY,
    queryFn: async () => read<Schemas["SettingsTopic"][]>("/api/v1/config/schema"),
  });
  if (isError) return null;
  if (data === undefined) return undefined;
  const settings = data.flatMap((topic) => topic.settings);
  const parts = Object.entries(GENERAL_SETTINGS).map(([part, key]) => [part, settings.find((one) => one.key === key)] as const);
  if (parts.some(([, setting]) => setting?.raw == null)) return null;
  return {
    value: Object.fromEntries(parts.map(([part, setting]) => [part, setting!.raw])) as unknown as GeneralProfile,
    identifiers: Object.fromEntries(parts.map(([part, setting]) => [part, `${setting!.file}:${setting!.key}`])) as Record<GeneralPart, string>,
  };
}

/**
 * The general profile every acquisition starts from, as whoever may ask for a medium reads it.
 *
 * @returns The read.
 */
export function useGeneralProfile() {
  return useQuery({ queryKey: GENERAL_PROFILE_KEY, queryFn: async () => read<GeneralProfile>(GENERAL_PROFILE_KEY[0]) });
}

/**
 * What a save of the general profile came to.
 *
 * `waiting` is a write that left and is kept until the network is back; `conflict` is a file that moved on disk
 * under the edit, which no further press resolves; `blocked` is an edit left unsent because another edit of the
 * same file was refused.
 */
export type GeneralProfileSaved =
  | { kind: "saved" }
  | { kind: "waiting" }
  | { kind: "conflict" }
  | { kind: "blocked" }
  | { kind: "refused"; words: string };

/**
 * Saves the pending edits of the general profile — the write Réglages makes — and answers what came of it.
 *
 * THE ANSWER IS READ OFF THE EDITS THEMSELVES: a refusal the server gave is kept on the setting, an edit gone was
 * written, and an edit still pending was not — because its file moved on disk (a conflict), because its write is
 * kept until the network is back, or because another edit of the same file was refused and nothing was written.
 *
 * A SAVE THAT THROWS IS AN ANSWER TOO: the pending edits' save rethrows what is not a request's failure, and a
 * screen left waiting on it would keep its button busy and say nothing.
 *
 * @param identifiers Each edited setting's `<file>:<key>`.
 * @returns What the save came to; « waiting » too when no feature owns the pending edits.
 */
export async function saveGeneralProfile(identifiers: readonly string[]): Promise<GeneralProfileSaved> {
  const door = pendingEdits();
  if (door === undefined) return { kind: "waiting" };
  try {
    await door.save();
  } catch (failure) {
    return { kind: "refused", words: refusalWords(failure, "refusals.internal") };
  }
  const refusal = identifiers.map((one) => door.refusal(one)).find((one) => one !== undefined);
  if (refusal !== undefined) return { kind: "refused", words: failureWords(refusal) ?? refusalWords(refusal, "refusals.internal") };
  const left = identifiers.filter((one) => door.pending(one) !== undefined);
  if (left.length === 0) return { kind: "saved" };
  if (left.some((one) => door.conflicted(one))) return { kind: "conflict" };
  return { kind: left.some((one) => door.held(one)) ? "waiting" : "blocked" };
}

// The sentence of each outcome that is not the server's own refusal.
const GENERAL_PROFILE_SAID = {
  saved: "screens.profile.savedDefault",
  waiting: "screens.profile.held",
  conflict: "screens.profile.conflictDefault",
  blocked: "screens.profile.blockedDefault",
} as const;

/**
 * Says what a save of the general profile came to.
 *
 * @param answered The save's outcome.
 * @param audio Whether the accepted audio was part of it: the web process keeps the one it started with
 *     (`app/configuration/switches.py` reads the rest again at each pass), so a restart is owed for it alone.
 * @returns The sentence the screen draws.
 */
export function generalProfileSaid(answered: GeneralProfileSaved, audio: boolean): string {
  if (answered.kind === "refused") return answered.words;
  const said = i18next.t(GENERAL_PROFILE_SAID[answered.kind]);
  return answered.kind === "saved" && audio ? `${said} ${i18next.t("screens.profile.restartOwed")}` : said;
}
