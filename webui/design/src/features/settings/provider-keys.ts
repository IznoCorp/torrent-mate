// Which metadata provider cannot run for want of its key.
//
// THE ENGINE'S OWN RULE (`personalscraper/api/_activation.py`, `PROVIDER_CREDS`): a provider runs when it is enabled
// AND its credential is provisioned. A switch showing « actif » over a missing key promised a provider that is never
// called (dev audit D23); DOIT-2 asks the screen to say what does not happen, and why. IMDb and Rotten Tomatoes are
// facades over the OMDb key, as the engine has them.
import { valueShown } from "./catalog";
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

/** A provider's switch. */
const SWITCH_KEY = /^metadata\.providers\.([a-z_]+)\.enabled$/;
/** A provider's place in an order of preference: `metadata.priorities.<use>.<provider>`. */
const PRIORITY_KEY = /^metadata\.priorities\.[a-z_]+\.([a-z_]+)$/;

/**
 * The key a setting's provider lacks, when the setting shows that provider as one that runs.
 *
 * Args:
 *     setting: The setting the row shows.
 *     settings: Every setting, flat, to find the provider's switch.
 *     secrets: The secrets, as the layer answers whether each is set.
 *     pending: The edits made and not yet written, keyed by identifier.
 *
 * Returns:
 *     The absent secret's key — the provider's switch and its priority rows carry it while the provider is
 *     enabled; null for anything else, a provider with its key, or secrets not yet read.
 */
export function missingKeyOf(
  setting: Setting,
  settings: readonly Setting[],
  secrets: readonly Secret[],
  pending: ReadonlyMap<string, unknown>,
): string | null {
  const provider = (SWITCH_KEY.exec(setting.key) ?? PRIORITY_KEY.exec(setting.key))?.[1];
  const needed = provider === undefined ? undefined : PROVIDER_SECRET[provider];
  if (provider === undefined || needed === undefined) return null;
  const toggle = settings.find((one) => one.file === setting.file && one.key === `metadata.providers.${provider}.enabled`);
  if (toggle === undefined || valueShown(toggle, pending) !== true) return null;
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
 * The recommendation source a provider's switch names, when the last refresh found it refusing our key (row 916).
 *
 * @param setting The setting the row shows; only a provider's switch names a source.
 * @param sources The sources the server served.
 * @returns The refusing source, or undefined.
 */
export function refusingProvider(setting: Setting, sources: readonly RecommendationSource[]): RecommendationSource | undefined {
  const provider = SWITCH_KEY.exec(setting.key)?.[1];
  return sources.find((source) => source.outcome === "refused" && source.provider === provider);
}
