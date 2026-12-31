// What an act does to the lists of an answer it was taken on: to EVERY list, never to the ones it names.
//
// A card taken out of two named lists stayed drawn by a third (« À traiter » draws the queue's `arrivals` beside its
// `blocked`), so a folder just answered stood there until the next read. One walk, for every act that takes a card
// out, puts it back or sets it aside; it knows no list's name (invariant 10).

/**
 * Applies one change to every list an answer carries; what is no list stays as it is.
 *
 * @param answer The answer, as the cache holds it.
 * @param change What each list becomes, by its name.
 * @returns The answer, its lists changed.
 */
export function onEachList<Card, Answer extends object>(
  answer: Answer, change: (cards: Card[], name: keyof Answer) => Card[],
): Answer {
  return Object.fromEntries(Object.entries(answer).map(([name, value]) => [
    name, Array.isArray(value) ? change(value as Card[], name as keyof Answer) : value,
  ])) as Answer;
}
