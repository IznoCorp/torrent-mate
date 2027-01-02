// WHAT ONE ACQUISITION CHANGES IN THE QUALITY PROFILE, for itself alone (the operator, 2026-08-30: « une surcharge
// propre à l'acquisition, jamais l'édition du profil lui-même »). The contract's `ProfileOverride`.
//
// ONLY WHAT WAS CHANGED IS HELD. A field left out follows the profile, its later edits included, so a choice taken back
// is REMOVED here and never written as the profile's value of the day.
import type { TFunction } from "i18next";
import type { Schemas } from "./contract-schemas";

export type ProfileOverride = Schemas["ProfileOverride"];

/** A criterion one title may keep to some values of. */
export type KeptCriterion = "sources" | "codecs" | "tracks";
/** A criterion one title may put a value of first, as the ranking names it. */
export type PreferredCriterion = keyof NonNullable<ProfileOverride["prefers"]>;

/** What the contract offers for each, in the order it is drawn; the types refuse a value the contract does not name. */
export const KEPT_VALUES = {
  sources: ["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"],
  codecs: ["x265", "x264", "AV1"],
  tracks: ["MULTI", "VFF", "VFQ", "VF"],
} as const satisfies { [One in KeptCriterion]: readonly NonNullable<ProfileOverride[One]>[number][] };

/** The resolutions one title may prefer, lowest first. */
export const PREFERRED_RESOLUTIONS = ["720p", "1080p", "2160p"] as const;

/** The criterion of the ranking each kept one is preferred under. */
export const PREFERRED_AS = { sources: "source", codecs: "codec", tracks: "language" } as const;

/**
 * Keeps one title to some values of a criterion.
 *
 * A PREFERENCE FOR A VALUE NO LONGER KEPT GOES WITH IT: what is refused cannot pass first.
 *
 * @param override What the title changes.
 * @param criterion The criterion.
 * @param values The values kept; none follows the profile.
 * @returns What the title changes now.
 */
export function keepOnly(override: ProfileOverride, criterion: KeptCriterion, values: readonly string[]): ProfileOverride {
  const { [criterion]: _before, ...rest } = override;
  // IN THE LIST'S OWN ORDER, so that the same choice ticked in another order is the same override.
  const kept = KEPT_VALUES[criterion].filter((one) => values.includes(one));
  const preferred = override.prefers?.[PREFERRED_AS[criterion]];
  const next = kept.length === 0 ? rest : { ...rest, [criterion]: kept };
  return preferred !== undefined && kept.length > 0 && !values.includes(preferred)
    ? prefer(next, PREFERRED_AS[criterion], null) : next;
}

/**
 * Puts one value of a criterion first for one title.
 *
 * @param override What the title changes.
 * @param criterion The criterion, as the ranking names it.
 * @param value The value; null follows the ranking.
 * @returns What the title changes now.
 */
export function prefer(override: ProfileOverride, criterion: PreferredCriterion, value: string | null): ProfileOverride {
  const { prefers, ...rest } = override;
  const { [criterion]: _before, ...others } = prefers ?? {};
  const next = value === null ? others : { ...others, [criterion]: value };
  return Object.keys(next).length === 0 ? rest : { ...rest, prefers: next };
}

/**
 * Whether two overrides change the same things.
 *
 * @param one The first.
 * @param other The second.
 * @returns True when they do, whatever the order their values are held in.
 */
export function sameOverride(one: ProfileOverride, other: ProfileOverride): boolean {
  const spelled = (override: ProfileOverride) => JSON.stringify([
    ...(["sources", "codecs", "tracks"] as const).map((criterion) => [...(override[criterion] ?? [])].sort()),
    ...(["resolution", "source", "codec", "language"] as const).map((criterion) => override.prefers?.[criterion] ?? null),
  ]);
  return spelled(one) === spelled(other);
}

/**
 * Whether an override keeps the title to some values, whatever it prefers.
 *
 * @param override What the title changes.
 * @returns True when a release may be refused by it.
 */
export function restricts(override: ProfileOverride): boolean {
  return (["sources", "codecs", "tracks"] as const).some((criterion) => (override[criterion]?.length ?? 0) > 0);
}

/** What a minimum resolution is set to: a resolution, or `any`, which refuses none. */
export type Floor = Schemas["GeneralProfile"]["minResolution"];

/**
 * A minimum resolution, in words.
 *
 * @param floor It.
 * @param t The catalogue.
 * @returns « 1080p ou mieux », or « toutes les résolutions ».
 */
export function floorWords(floor: string, t: TFunction): string {
  return floor === "any" ? t("screens.profile.anyResolution") : `${floor} ${t("screens.profile.orBetter")}`;
}

/**
 * The general profile, in words.
 *
 * @param profile It.
 * @param t The catalogue.
 * @returns « 1080p ou mieux · VF · toutes les sources · x265, x264 · x265 d'abord ».
 */
export function generalWords(profile: Schemas["GeneralProfile"], t: TFunction): string {
  return [
    floorWords(profile.minResolution, t),
    profile.audio.join(", "),
    profile.sources.length === KEPT_VALUES.sources.length ? t("screens.profile.everySource") : profile.sources.join(", "),
    profile.codecs.length === KEPT_VALUES.codecs.length ? t("screens.profile.everyCodec") : profile.codecs.join(", "),
    ...[profile.preferredSource, profile.preferredCodec].filter((one) => one !== "ranking")
      .map((value) => t("screens.profile.first", { value })),
  ].join(" · ");
}

/**
 * Everything a title changes in the general profile, in words.
 *
 * @param now The title's profile.
 * @param t The catalogue.
 * @returns « 1080p ou mieux · VOSTFR acceptée · BluRay seulement »; an empty text where it changes nothing.
 */
export function profileWords(now: { floor: string | null; subtitlesAccepted: boolean; override: ProfileOverride }, t: TFunction): string {
  return [
    now.floor === null ? "" : floorWords(now.floor, t),
    now.subtitlesAccepted ? t("surfaces.card.subtitlesAccepted") : "",
    overrideWords(now.override, t),
  ].filter((one) => one !== "").join(" · ");
}

/**
 * What an override changes, in words.
 *
 * @param override What the title changes.
 * @param t The catalogue.
 * @returns « BluRay, WEB-DL seulement · x264 d'abord »; an empty text where it changes nothing.
 */
export function overrideWords(override: ProfileOverride | undefined, t: TFunction): string {
  const kept = (["sources", "codecs", "tracks"] as const).flatMap((criterion) => {
    const values = override?.[criterion] ?? [];
    return values.length === 0 ? [] : [t("screens.profile.only", { values: values.join(", ") })];
  });
  const first = (["resolution", "source", "codec", "language"] as const).flatMap((criterion) => {
    const value = override?.prefers?.[criterion];
    return value === undefined ? [] : [t("screens.profile.first", { value })];
  });
  return [...kept, ...first].join(" · ");
}
