// A role as the page says it: TMDB writes its own remarks in English beside the character's name, « Marge (voice) »,
// « Self - Host », « Self (archive footage) ». Those fixed words are said in the reader's language; a character's
// name is never touched.
import type { TFunction } from "i18next";

/** The remarks TMDB puts between parentheses, by the words it writes them with. */
const MARKS = {
  voice: "voice",
  "singing voice": "singing_voice",
  uncredited: "uncredited",
  "archive footage": "archive_footage",
  "archive sound": "archive_sound",
  "archive sounds": "archive_sound",
} as const;

/** What someone does in their own role, among the words TMDB uses again and again. */
const PARTS = { host: "host", guest: "guest", narrator: "narrator" } as const;

/** « Self », alone or followed by its part: a hyphen without spaces is a name's (« Self-Destruct Voice »). */
const SELF = /^(?:self|himself|herself)(?:\s+[-:]\s*(.*)|\s*)$/i;

/**
 * The words for a remark between parentheses.
 *
 * @param inside What the parentheses hold.
 * @param t The catalogue.
 * @returns The remark in the reader's language; null when one of its words is not a remark of TMDB's.
 */
function markWords(inside: string, t: TFunction): string | null {
  const marks = inside.split(/\s*,\s*|\s+-\s+/).map((one) => MARKS[one.trim().toLowerCase() as keyof typeof MARKS]);
  return marks.some((one) => one === undefined) ? null : marks.map((one) => t(`screens.media.roleMarks.${one}`)).join(", ");
}

/**
 * A role in the reader's language.
 *
 * @param role The role as the provider writes it.
 * @param t The catalogue.
 * @returns The same role, TMDB's own remarks said in words.
 */
export function roleWords(role: string, t: TFunction): string {
  const remarks: string[] = [];
  let name = role.trim();
  // FROM THE END, ONE AT A TIME: a parenthesis that is no remark (« Bart (17 ans) ») is the character's, and ends it.
  for (let last = /^(.*?)\s*\(([^()]*)\)$/.exec(name); last !== null; last = /^(.*?)\s*\(([^()]*)\)$/.exec(name)) {
    const said = markWords(last[2], t);
    if (said === null) break;
    remarks.unshift(`(${said})`);
    name = last[1];
  }
  const self = SELF.exec(name);
  if (self !== null) {
    const part = self[1]?.trim() ?? "";
    const known = PARTS[part.toLowerCase() as keyof typeof PARTS];
    name = part === "" ? t("screens.media.roleSelf")
      : t("screens.media.roleSelfAs", { as: known === undefined ? part : t(`screens.media.roleSelfParts.${known}`) });
  }
  return [name, ...remarks].filter(Boolean).join(" ");
}
