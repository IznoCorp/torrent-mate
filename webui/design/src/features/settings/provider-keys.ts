// Which metadata provider cannot run for want of its key.
//
// THE ENGINE'S OWN RULE (`personalscraper/api/_activation.py`, `PROVIDER_CREDS`): a provider runs when a chain of
// `providers.json5` lists it AND its credential is provisioned. A place in an order shown over a missing key promised
// a provider that is never called (dev audit D23); DOIT-2 asks the screen to say what does not happen, and why. IMDb
// and Rotten Tomatoes are facades over the OMDb key, as the engine has them.
import type { Secret, Setting } from "./types";
import type { RecommendationSource } from "../../lib/recommendation-sources";

/** The secret each metadata provider needs, as the engine's `PROVIDER_CREDS` names it. */
const PROVIDER_SECRET: Readonly<Record<string, string>> = {
  tmdb: "TMDB_API_KEY",
  tvdb: "TVDB_API_KEY",
  omdb: "OMDB_API_KEY",
  imdb: "OMDB_API_KEY",
  rotten_tomatoes: "OMDB_API_KEY",
  trakt: "TRAKT_CLIENT_ID",
};

/** A provider's place in an order: `metadata.priorities.<use>.<provider>`, or a chain's, `providers.<capability>.<provider>`. */
const ORDER_KEY = /^(?:metadata\.priorities\.[a-z_]+|providers\.[A-Za-z]+)\.([a-z_]+)$/;
/** A source's place among the recommendations': the row that shows it as one that answers. */
const SOURCE_KEY = /^providers\.RecommendationProvider\.([a-z_]+)$/;

/**
 * The key a setting's provider lacks, when the setting shows that provider as one that runs.
 *
 * Args:
 *     setting: The setting the row shows.
 *     secrets: The secrets, as the layer answers whether each is set.
 *
 * Returns:
 *     The absent secret's key — the rows of the provider's places in the orders carry it; null for anything else, a
 *     provider with its key, or secrets not yet read.
 */
export function missingKeyOf(
  setting: Setting, secrets: readonly Secret[],
): string | null {
  const provider = ORDER_KEY.exec(setting.key)?.[1];
  const needed = provider === undefined ? undefined : PROVIDER_SECRET[provider];
  if (needed === undefined) return null;
  // ONLY A SECRET THE LAYER SAYS IS NOT SET: one it does not list is not known to be missing.
  return secrets.some((secret) => secret.key === needed && !secret.defined) ? needed : null;
}

/**
 * The recommendation source that refuses the key a secret holds, when the last refresh found it so (row 916).
 *
 * READ, NEVER GUESSED: the server serves each source's last outcome; a key « définie » that the source refuses is
 * not said « définie » alone.
 *
 * @param secret The secret's key.
 * @param sources The sources the server served.
 * @returns The refusing source, or undefined.
 */
export const refusingSecret = (secret: string, sources: readonly RecommendationSource[]): RecommendationSource | undefined =>
  sources.find((source) => source.outcome === "refused" && PROVIDER_SECRET[source.provider] === secret);

/**
 * The recommendation source a row names, when the last refresh found it refusing our key (row 916).
 *
 * @param setting The setting the row shows; only its place among the recommendations' sources names one.
 * @param sources The sources the server served.
 * @returns The refusing source, or undefined.
 */
export function refusingProvider(setting: Setting, sources: readonly RecommendationSource[]): RecommendationSource | undefined {
  const provider = SOURCE_KEY.exec(setting.key)?.[1];
  return sources.find((source) => source.outcome === "refused" && source.provider === provider);
}
