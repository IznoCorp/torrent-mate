// The i18n bootstrap. `publicDir: false` (vite.config.mjs) forbids fetching
// resource files at runtime, so `fr.json` and `en.json` are STATIC imports —
// bundled, not requested — which is also why `resolveJsonModule` had to be turned on
// (tsconfig.json). Imported once, for its side effect, before the shell
// mounts (`shell.tsx`'s first import): every component that calls
// `useTranslation()` after that point finds `i18next` already initialised.
//
// WHICH LANGUAGE (the operator, 2026-10-03, FG-1 B; 2026-10-04, OPEN-2 B): the
// SIGNED-IN ACCOUNT's — an account field, chosen in Profil, the same on every
// device (`lib/account.ts` follows it). Before anyone is signed in, the
// browser's, when it is French or English; English otherwise.
import i18next from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import fr from "./fr.json";

// A WORD'S VARIABLES ARE NOT TYPED HERE: the resources are not declared to
// i18next's types, so its strict interpolation check (on by default since 27)
// reads no variable and only refuses a `t` passed to a helper typed on a string
// key.
declare module "i18next" {
  interface CustomTypeOptions {
    strictInterpolationChecks: false;
  }
}

/** A language the interface speaks — the contract's `Language`. */
export type Language = "fr" | "en";

/** The languages the interface speaks, in no order. */
export const LANGUAGES: readonly Language[] = ["fr", "en"];

/** The language when nothing names one (OPEN-2 B). */
export const DEFAULT_LANGUAGE: Language = "en";

/**
 * The browser's language, as the interface speaks it.
 *
 * THE FIRST TAG THE INTERFACE SPEAKS, in the browser's order of preference —
 * the same reading the design host gives `Accept-Language`, so the sign-in
 * page it serves and the prototype's own agree.
 *
 * @param tags The browser's languages, most preferred first (`navigator.languages`).
 * @returns The first one whose primary subtag is French or English; English when none is.
 */
export function browserLanguage(
  tags: readonly string[] = globalThis.navigator?.languages ?? [],
): Language {
  for (const tag of tags) {
    const primary = tag.split("-")[0]?.toLowerCase();
    if (LANGUAGES.includes(primary as Language)) return primary as Language;
  }
  return DEFAULT_LANGUAGE;
}

/**
 * Words every element of the document that names its words by key.
 *
 * THE MARKUP THE JAVASCRIPT DOES NOT RENDER — the sign-in screen in
 * `index.html`, which the design host extracts and serves as its own page —
 * carries its French as the fallback a page without script shows, and the key
 * of its words beside it: `data-words` for the text, `data-words-label` for the
 * accessible name. React redraws its own words when the language changes; these
 * have to be told.
 *
 * @param root Where to look; the whole document by default.
 */
export function wordMarkup(
  root: ParentNode | undefined = globalThis.document,
): void {
  // A stand-in document (the unit suite's) may hold no query at all.
  if (typeof root?.querySelectorAll !== "function") return;
  for (const element of root.querySelectorAll<HTMLElement>("[data-words]")) {
    element.textContent = i18next.t(element.dataset.words!);
  }
  for (const element of root.querySelectorAll<HTMLElement>(
    "[data-words-label]",
  )) {
    element.setAttribute("aria-label", i18next.t(element.dataset.wordsLabel!));
  }
}

/**
 * Speaks one language from now on, everywhere at once and without a reload.
 *
 * @param language The language; anything the interface does not speak is English.
 */
export function speak(language: string | undefined): void {
  const chosen = LANGUAGES.includes(language as Language)
    ? (language as Language)
    : DEFAULT_LANGUAGE;
  if (i18next.language !== chosen) void i18next.changeLanguage(chosen);
}

// THE DOCUMENT FOLLOWS: its `lang` — what a screen reader pronounces and the
// browser hyphenates by — and the words of the markup no component draws.
i18next.on("languageChanged", (language) => {
  const root = globalThis.document?.documentElement;
  if (root) root.lang = language;
  wordMarkup();
});

void i18next.use(initReactI18next).init({
  lng: browserLanguage(),
  // NO FALLBACK: a word missing from the language spoken shows its key, never
  // the other language's word (a silent English word in a French page). English
  // when nothing names a language is `lng`'s rule (`browserLanguage`), not this.
  fallbackLng: false,
  supportedLngs: [...LANGUAGES],
  resources: { fr: { translation: fr }, en: { translation: en } },
  // React already escapes interpolated values when it renders text nodes,
  // so i18next's own escaping would double-encode them.
  interpolation: { escapeValue: false },
});

/** The variables of a sentence that hold a tracker's configuration key, or several joined by a comma. */
const TRACKER_VARIABLES = ["tracker", "trackers", "origin"] as const;

/**
 * A tracker's configuration key as the interface says it.
 *
 * @param key The key (« c411 »), or anything else.
 * @param language The language being spoken.
 * @returns Its name among the settings' subjects (« C411 »); the value itself when none is recorded.
 */
function trackerNamed(key: string, language: string): string {
  const names = i18next.getResource(language, "translation", "settings.subjects") as Record<string, string> | undefined;
  return names?.[key] ?? key;
}

// A name that starts with a vowel, accents apart; « y » and « h » are left alone, their elision being the word's own.
const VOWEL_FIRST = /^[aeiouœæ]/i;

/**
 * A sentence whose « de » before a variable is elided where the value starts with a vowel: « la demande d'Avatar ».
 *
 * THE CATALOGUE WRITES ONE SENTENCE FOR EVERY TITLE, so it cannot elide by itself: « La demande de Avatar 5 » was read
 * in the abandon's question (preprod reading, 2026-12-27). A title in quotes is not elided: the quote stands between.
 *
 * @param text The sentence, before its variables are put in.
 * @param data The variables.
 * @param language The language being spoken; one that elides nothing writes its two words alike.
 * @returns The sentence, its variables still to put in.
 */
function elided(text: string, data: unknown, language: string): string {
  const words = i18next.getResource(language, "translation", "elision") as { whole: string; short: string } | undefined;
  if (words === undefined || words.whole === words.short || !text.includes(`${words.whole}{{`)) return text;
  const beforeVariable = new RegExp(`(^|\\s)${words.whole}(?=\\{\\{(\\w+)\\}\\})`, "g");
  return text.replace(beforeVariable, (found, lead: string, variable: string) => {
    const value = (data as Record<string, unknown> | undefined)?.[variable];
    return typeof value === "string" && VOWEL_FIRST.test(value.normalize("NFD")) ? `${lead}${words.short}` : found;
  });
}

// A TRACKER IS WRITTEN ONE WAY, THE ROSTER'S (preprod reading, 2026-12-26): the roster and a tracker's panel
// said « C411 » and « DigitalCore », while every sentence that names a tracker — the torrent's panel, the
// removal and the deletion dialogs, the cross-seed's — interpolated the configuration key, « c411 ». The
// variable is named where the sentence is interpolated, so no sentence can write the key: a caller hands
// the key it holds and reads the name. A label that is the bare name goes through `lib/tracker-name.ts`.
const interpolator = i18next.services.interpolator;
const interpolate = interpolator.interpolate.bind(interpolator);
interpolator.interpolate = (text, data, language, options) => {
  let named = data;
  for (const variable of TRACKER_VARIABLES) {
    const value = (data as Record<string, unknown> | undefined)?.[variable];
    if (typeof value !== "string" || value === "") continue;
    const said = value.split(", ").map((one) => trackerNamed(one, language)).join(", ");
    if (said !== value) named = { ...named, [variable]: said };
  }
  return interpolate(elided(text, named, language), named, language, options);
};

export default i18next;
