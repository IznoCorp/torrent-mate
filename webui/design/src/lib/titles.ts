// A title's own words — what a medium's name reads as once the year a library
// appended to it is set aside.
//
// PURE, AND SHARED: the cards, the media screen, the release screens and the
// verbs all compare or abbreviate a title the same way, and a feature may not
// import another (invariant 7).

/**
 * The title without the year suffix some library titles carry, sometimes
 * doubled (« Silo (2023) (2023) »). It is not a word of the title: neither the
 * initials nor a comparison between two titles should see it.
 *
 * @param title The title.
 * @returns The title, its year suffixes removed.
 */
export function baseTitle(title: string): string {
  return String(title)
    .replace(/\s*\((?:19|20)\d{2}\)\s*/g, " ")
    .trim();
}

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
 * The follow a medium's title names, among the followed titles — THE ONE
 * READING of « is it followed » (B-676).
 *
 * A follow is recorded under a title without its year (« Silo » follows
 * « Silo (2023) »), so the two are compared by their base. The media sheet's
 * header, its « Informations » row and the library's delete dialog each had
 * their own test — the base title, the exact title, the exact title or an
 * incomplete show — and they disagreed on one screen: the dialog said « est
 * suivi » of a show nobody followed, and the sheet said « inactif ». Being
 * incomplete is not being followed: Incomplets offers its own « suivre ».
 *
 * @param followedTitles The titles of the follows.
 * @param title The medium's title.
 * @returns The follow's own title, or undefined when nothing follows it.
 */
export function followedAs(followedTitles: readonly string[], title: string): string | undefined {
  const base = baseTitle(title);
  return followedTitles.find((one) => baseTitle(one) === base);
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
