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

/** What is known of the copy a replacement is compared with. */
export type CopyInPlace = Schemas["ReplacedCopy"];

/**
 * Whether what a title puts first may let a version lower than the copy in place replace it.
 *
 * THE COPY IS COMPARED UNDER THE SAME PREFERENCE, and one outweighs what the ranking gives any other criterion: « 720p
 * d'abord » puts a 720p above a 2160p, and « BluRay d'abord » a BluRay of any resolution above a WEB-DL.
 *
 * @param override What the title changes.
 * @param copy The copy in place, as it is known.
 * @returns True when it may; false where nothing is known to compare.
 */
export function mayLower(override: ProfileOverride | undefined, copy: Pick<CopyInPlace, "resolution" | "source"> | undefined): boolean {
  const { resolution, source } = override?.prefers ?? {};
  if (copy === undefined) return false;
  const order: readonly string[] = PREFERRED_RESOLUTIONS;
  if (resolution !== undefined && copy.resolution !== undefined && order.indexOf(resolution) < order.indexOf(copy.resolution)) return true;
  return source !== undefined && source !== copy.source && (copy.source !== undefined || copy.resolution !== undefined);
}

/** The whole profile a film is searched under, which a replacement's confirmation shows and fixes. */
export type ProfileInForce = Schemas["ProfileInForce"];

/**
 * Whether a standing replacement was confirmed under another profile than the one a title has now.
 *
 * @param now The title's profile.
 * @param copy The copy in place, with the profile its confirmation showed.
 * @returns True when they differ in any part: the replacement then takes nothing the confirmed one would not.
 */
export function unconfirmed(now: ProfileInForce, copy: CopyInPlace | undefined): boolean {
  if (copy === undefined) return false;
  const { floor, subtitlesAccepted, override } = copy.confirmed;
  return floor !== now.floor || subtitlesAccepted !== now.subtitlesAccepted || !sameOverride(override, now.override);
}

/**
 * Everything a title changes in the default profile, in words.
 *
 * @param now The title's profile.
 * @param t The catalogue.
 * @returns « 1080p ou mieux · VOSTFR acceptée · BluRay seulement »; an empty text where it changes nothing.
 */
export function profileWords(now: Omit<ProfileInForce, "floor"> & { floor: string | null }, t: TFunction): string {
  return [
    now.floor === null ? "" : `${now.floor} ${t("screens.profile.orBetter")}`,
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
