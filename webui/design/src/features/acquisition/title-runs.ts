// A sentence that ends on a title, cut so the title stands out in bold.
//
// THE SENTENCE IS READ WHOLE, title in place: the word before a title depends on it (« la demande d'Avatar »), and a
// sentence cut in the catalogue before the title could not know it.

/**
 * The runs of a sentence that ends on a title.
 *
 * @param sentence The sentence, its title put in.
 * @param title The title it ends on.
 * @returns What comes before the title, then the title in bold; the sentence whole where it does not end on it.
 */
export function titledRuns(sentence: string, title: string): { text: string; strong?: boolean }[] {
  return title !== "" && sentence.endsWith(title) // title-ok: where a sentence draws the title, for its typography
    ? [{ text: sentence.slice(0, -title.length) }, { text: title, strong: true }]
    : [{ text: sentence }];
}
