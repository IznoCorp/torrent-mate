// The name of the medium chosen for a folder, told apart from the folder's own title and from the other candidates.
import { mediumNamed } from "../../lib/medium-named";
import { folderTitle } from "../../lib/titles";
import type { PendingDecision, SettledDecision } from "./types";

/** The medium chosen: its title, its number, and its year where the choice carried one. */
type Chosen = { title: string; provider?: string; providerId?: number; year?: number | null };

/**
 * The year a folder's name carries.
 *
 * @param folder The folder, a path or a title.
 * @returns The year; undefined where it carries none.
 */
function yearOf(folder: string): number | undefined {
  const found = /\(((?:19|20)\d{2})\)\s*$/.exec(folder);
  return found === null ? undefined : Number(found[1]);
}

/**
 * Names the medium chosen, as « identifié comme » and « Choix enregistré » say it.
 *
 * @param chosen The medium.
 * @param decision The decision it answers, where it is known: its folder's title and year, and what it offered.
 * @param folder The folder, where a sentence says it.
 * @returns The name, in its quotation marks.
 */
export function chosenNamed(
  chosen: Chosen, decision: PendingDecision | SettledDecision | undefined, folder?: string,
): string {
  const { title, provider, providerId: id } = chosen;
  const offered = decision?.candidates ?? [];
  const itself = offered.find((one) => one.provider === provider && one.id === id);
  const held = [decision?.title, folder === undefined ? undefined : folderTitle(folder)]
    .filter((name) => name !== undefined)
    .map((name) => ({ title: name, year: decision?.year ?? yearOf(folder ?? decision?.folder ?? "") }));
  return mediumNamed({ title, provider, id, year: chosen.year ?? itself?.year },
    [...held, ...offered.filter((one) => one !== itself)]);
}
