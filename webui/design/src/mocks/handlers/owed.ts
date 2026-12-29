// What the filed media still miss: the maintenance list, and the same facts on each medium's sheet.
import OWED from "../seeds/owed.json" with { type: "json" };
import STILL_IN_PLEX from "../seeds/still-in-plex.json" with { type: "json" };
import { GET, route } from "./shared.ts";
import type { MockRoute } from "../router";
import type { components } from "../../contract/types";

const MEDIA = OWED as components["schemas"]["OwedMedium"][];
const STILL = STILL_IN_PLEX as components["schemas"]["StillInPlex"][];

/**
 * What the medium of some titles misses, as its sheet carries it.
 *
 * @param titles Every title the identity names.
 * @returns The property, or nothing: a sheet that misses nothing says nothing.
 */
export function owedOf(titles: string[]): { owed?: components["schemas"]["OwedThing"][] } {
  const found = MEDIA.find((one) => titles.includes(one.title));
  return found === undefined ? {} : { owed: found.things };
}

/** Every route this subject answers. */
export function owedRoutes(): MockRoute[] {
  return [route("readOwedMedia", GET, "/maintenance/owed", () => ({ media: MEDIA, stillInPlex: STILL }))];
}
