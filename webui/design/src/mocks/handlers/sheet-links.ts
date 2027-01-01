// What a media sheet links to: its people, studios, networks and saga, by the ids the exploration pages open.
//
// ITS OWN MODULE: the sheet's handler is reached by scripts that run under plain node, which the signed-in identity the
// exploration handlers read does not load under.
import SEED from "../seeds/explore.json" with { type: "json" };
import type { components } from "../../contract/types";

type Schemas = components["schemas"];

/** The name each id was last linked under, so that a person's page says the name its sheet said. */
export const linkedAs = new Map<number, string>();

/**
 * What a sheet says of the people, studios and saga it links to.
 *
 * @param kind The medium's kind.
 * @param directors Its directors' names.
 * @param cast Its cast.
 * @returns The sheet's added fields, its cast carrying the ids.
 */
export function sheetLinks(
  kind: string,
  directors: string[],
  cast: Schemas["CastMember"][],
): Partial<Schemas["MediaSheet"]> {
  const { directorIds, castIds, studios, networks, saga } = SEED.sheet;
  const directorPeople = directors.slice(0, directorIds.length).map((name, place) => ({ id: directorIds[place], name }));
  const members = cast.map((member, place) => (place < castIds.length ? { ...member, personId: castIds[place] } : member));
  for (const one of directorPeople) linkedAs.set(one.id, one.name);
  members.forEach((member) => { if (member.personId !== undefined) linkedAs.set(member.personId, member.name); });
  return {
    cast: members,
    studios,
    ...(directorPeople.length > 0 ? { directorPeople } : {}),
    ...(kind === "show" ? { networks } : { saga }),
  };
}
