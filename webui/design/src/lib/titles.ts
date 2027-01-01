// A title's own words — what a medium's name reads as once the year a library
// appended to it is set aside.
//
// PURE, AND SHARED: the cards, the media screen, the release screens and the
// verbs all abbreviate a title the same way, and a feature may not import
// another (invariant 7). WHICH media are one is `same-medium.ts`'s to say.
import { baseTitle } from "./same-medium";

export { baseTitle };

/**
 * What a folder is called on screen: its title, never the path that holds it.
 *
 * A DECISION'S FOLDER IS A PATH where the server serves it, and « Corriger » opens its screen on it: the path stays the
 * screen's identity, and only its title is drawn, searched and said. A card's own title is kept as it is, a slash of
 * its own included.
 *
 * @param folder The folder: an absolute path, or a card's title.
 * @returns The last name of a path, its year set aside; else the title given.
 */
export function folderTitle(folder: string): string {
  if (!folder.startsWith("/")) return folder;
  const name = folder.split("/").filter(Boolean).pop() ?? folder;
  return baseTitle(name) || name;
}

/**
 * The first letters of the title's first two words, uppercased — what a poster
 * with no picture shows.
 *
 * @param title The title.
 * @returns One or two letters.
 */
export function initials(title: string): string {
  const words = baseTitle(title).split(/\s+/).filter(Boolean);
  // BY CHARACTER, NOT BY HALF OF ONE: a word that opens on an emoji was cut in two.
  return words.slice(0, 2).map((word) => Array.from(word)[0]).join("").toUpperCase();
}
