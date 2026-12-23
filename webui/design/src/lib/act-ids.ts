// THE ID AN ACT CARRIES BESIDE ITS VERB (served-state P1, DESIGN § 3.3).
//
// A card's or a panel's act names its medium for the operator — the verb's value is the title, the
// words of the toast and of the harness's selectors — and ADDRESSES it by the id the server served:
// the journey's key for a tunnel's act, the follow's key for a follow's, the acquisition's id for the
// queue edit. The id rides on the element beside the verb, as the staged medium does (`STAGED_MEDIUM`,
// row 106), and the verb reads it off the element it was tapped on. A verb never looks a title up
// again: two cards share a title — two episodes of one show, two films of one name — and a title
// found again lands on the first.
//
// AN ACT WHOSE ID IS NULL IS NOT OFFERED (`idOffered`): `acquisitionId` is null for a direct add,
// `journeyId` until a tunnel carries the card. A verb tapped with no id refuses, and says so.

/** The attribute a tunnel's act carries its journey's key in: `data-journey-id` on a foot, `journey-id` in a panel target. */
export const JOURNEY_ID = "journey-id";

/** The attribute a follow's act carries its follow's key in (`<provider>:<providerId>`). */
export const FOLLOW_KEY = "follow-key";

/** The attribute a queue edit carries its card's acquisition id in. */
export const ACQUISITION_ID = "acquisition-id";

/** The `dataset` keys of the three attributes above, which is how an element is read. */
type CarriedKey = "journeyId" | "followKey" | "acquisitionId";

/**
 * What an act writes of an id beside its verb: the id itself, an empty value where none is served.
 *
 * @param id The served id.
 * @returns The attribute's value.
 */
export function carriedId(id: string | null | undefined): string {
  return id ?? "";
}

/**
 * Whether an act is offered for the id it would carry.
 *
 * @param id The served id.
 * @returns True when the card serves one — otherwise the act is not offered, never found by its title.
 */
export function idOffered(id: string | null | undefined): id is string {
  return id !== null && id !== undefined && id !== "";
}

/**
 * The id a tapped element carries.
 *
 * @param element The element the tap was answered on.
 * @param key The id's `dataset` key.
 * @returns The id, or null where the element carries none — an absent attribute and an empty one say the same.
 */
export function idOn(element: HTMLElement | undefined, key: CarriedKey): string | null {
  const carried = element?.dataset[key];
  return carried === undefined || carried === "" ? null : carried;
}
