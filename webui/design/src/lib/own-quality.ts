// What the quality screen reads and writes: the account's own floor on one acquisition and the floor in force
// (§ 17; round 10 Q6), and the default profile's accepted audio. The screen belongs to the releases feature and
// may import neither the acquisition feature nor the settings one (invariant 7), so both live here.
//
// THE SERVER HOLDS TWO THINGS, and the screen offers no control beyond them: what one acquisition changes in the
// profile, in one write (`setAcquisitionProfile`: the caller's own floor, the VOSTFR exception, the override), and the
// audio every other accepts (`acquire.accepted_audio`, a configuration setting written as Réglages writes any other).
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

// The follows' own read — the key the acquisition feature reads them under.
const FOLLOWS_KEY = ["/api/v1/acquisition/followed"];

// The settings catalogue — the key Réglages reads it under.
const CATALOGUE_KEY = ["/api/v1/config/schema"];

/** The setting that holds the audio a release must carry, for every follow. */
export const ACCEPTED_AUDIO_KEY = "acquire.accepted_audio";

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
 * The follow a screen is about, as the follows' read answers it: by its key where the screen holds one, else by
 * the title.
 *
 * @param title The acquisition.
 * @param followKey The follow's key (`provider:id`), when the screen's address carries it.
 * @returns The follow, or undefined when none answers.
 */
export function useFollowOf(title: string, followKey = ""): Schemas["Follow"] | undefined {
  return useFollows()?.find((one) => (followKey === "" ? one.title === title : followKeyOf(one) === followKey));
}

/**
 * Whether the follows were read.
 *
 * @returns True once the follows' read answered, whatever it holds.
 */
export function useFollowsRead(): boolean {
  return useFollows() !== undefined;
}

/** The follow a quality screen is about, and whether its address names more than one. */
export type FollowAt = {
  /** The follow, or undefined when none answers or several do. */
  follow: Schemas["Follow"] | undefined;
  /** True when the address is a title several follows carry: none is picked. */
  ambiguous: boolean;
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
 * address that is a title — a card no identity names, a link written before — finds its follow only when ONE
 * follow carries that title: two media may share one, and the first of them is not the one asked for.
 *
 * @param subject The address: a follow's key, or a title.
 * @param kind The medium's kind, where the address says it: no season of a film is asked once.
 * @returns The follow or the request, and whether the address was ambiguous.
 */
export function useFollowAt(subject: string, kind?: "movie" | "show"): FollowAt {
  const { data: follows, error, isError } = useFollowsQuery();
  const keyed = follows?.find((one) => followKeyOf(one) === subject);
  // NO FOLLOW CARRIES THE KEY: a season asked once may.
  const asked = useRequestOf(
    follows !== undefined && keyed === undefined && kind !== "movie" && FOLLOW_KEY_ADDRESS.test(subject) ? subject : null,
  );
  if (follows === undefined) return { follow: undefined, ambiguous: false, read: false, ...(isError ? { failure: error } : {}) };
  if (keyed !== undefined) return { follow: keyed, ambiguous: false, read: true };
  const titled = follows.filter((one) => one.title === subject);
  if (titled.length === 0 && asked.fetchStatus !== "idle" && asked.data === undefined)
    return { follow: undefined, ambiguous: false, read: false };
  if (titled.length === 0 && asked.data?.[0] !== undefined)
    return { follow: asked.data[0], ambiguous: false, request: true, read: true };
  if (titled.length === 0 && asked.isError) return { follow: undefined, ambiguous: false, read: false, failure: asked.error };
  return { follow: titled.length === 1 ? titled[0] : undefined, ambiguous: titled.length > 1, read: true };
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

/** The accepted audio as the catalogue serves it, and the identifier its edit is filed under. */
export type AcceptedAudio = {
  /** `<file>:<key>`, as the pending edits name a setting. */
  identifier: string;
  /** The audio tiers the file holds. */
  value: string[];
};

/**
 * The default profile's accepted audio, read from the settings catalogue.
 *
 * @returns The setting; undefined while the catalogue is unread, null when it serves no such setting or failed.
 */
export function useAcceptedAudio(): AcceptedAudio | null | undefined {
  const { data, isError } = useQuery({
    queryKey: CATALOGUE_KEY,
    queryFn: async () => read<Schemas["SettingsTopic"][]>("/api/v1/config/schema"),
  });
  if (isError) return null;
  if (data === undefined) return undefined;
  const setting = data.flatMap((topic) => topic.settings).find((one) => one.key === ACCEPTED_AUDIO_KEY);
  if (setting === undefined || !Array.isArray(setting.raw)) return null;
  return { identifier: `${setting.file}:${setting.key}`, value: (setting.raw as unknown[]).map(String) };
}

/**
 * What a save of the default profile came to.
 *
 * `waiting` is a write that left and is kept until the network is back; `conflict` is a file that moved on disk
 * under the edit, which no further press resolves; `blocked` is an edit left unsent because another edit of the
 * same file was refused.
 */
export type DefaultProfileSaved =
  | { kind: "saved" }
  | { kind: "waiting" }
  | { kind: "conflict" }
  | { kind: "blocked" }
  | { kind: "refused"; words: string };

/**
 * Saves the pending edit of the accepted audio — the write Réglages makes — and answers what came of it.
 *
 * THE ANSWER IS READ OFF THE EDITS THEMSELVES: a refusal the server gave is kept on the setting, an edit gone was
 * written, and an edit still pending was not — because its file moved on disk (a conflict), because its write is
 * kept until the network is back, or because another edit of the same file was refused and nothing was written.
 *
 * A SAVE THAT THROWS IS AN ANSWER TOO: the pending edits' save rethrows what is not a request's failure, and a
 * screen left waiting on it would keep its button busy and say nothing.
 *
 * @param identifier The setting's `<file>:<key>`.
 * @returns What the save came to; « waiting » too when no feature owns the pending edits.
 */
export async function saveAcceptedAudio(identifier: string): Promise<DefaultProfileSaved> {
  const door = pendingEdits();
  if (door === undefined) return { kind: "waiting" };
  try {
    await door.save();
  } catch (failure) {
    return { kind: "refused", words: refusalWords(failure, "refusals.internal") };
  }
  const refusal = door.refusal(identifier);
  if (refusal !== undefined) return { kind: "refused", words: failureWords(refusal) ?? refusalWords(refusal, "refusals.internal") };
  if (door.pending(identifier) === undefined) return { kind: "saved" };
  if (door.conflicted(identifier)) return { kind: "conflict" };
  return { kind: door.held(identifier) ? "waiting" : "blocked" };
}

// The sentence of each outcome that is not the server's own refusal.
const DEFAULT_PROFILE_SAID = {
  saved: "screens.profile.savedDefault",
  waiting: "screens.profile.held",
  conflict: "screens.profile.conflictDefault",
  blocked: "screens.profile.blockedDefault",
} as const;

/**
 * Says what a save of the default profile came to.
 *
 * @param answered The save's outcome.
 * @returns The sentence the screen draws.
 */
export function defaultProfileSaid(answered: DefaultProfileSaved): string {
  if (answered.kind === "refused") return answered.words;
  const said = i18next.t(DEFAULT_PROFILE_SAID[answered.kind]);
  // A WRITTEN FILE OWES A RESTART (`app/configuration/restart.py`): a supervisor's pass reads the configuration
  // afresh, the web process keeps the one it started with. Réglages draws that banner; this screen says it.
  return answered.kind === "saved" ? `${said} ${i18next.t("screens.profile.restartOwed")}` : said;
}
