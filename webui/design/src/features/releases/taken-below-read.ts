// The facts « already taken or held below » is judged on (`taken-below.ts`), read for a show alone.
import { useQuery } from "@tanstack/react-query";
import { useRights } from "../../lib/account";
import { mediaFilesQuery } from "../../lib/media-files";
import { mediaRefOf } from "../../lib/membership";
import { currentWorld, everyCard, useAcquisitionQueue } from "../../lib/queue";
import type { Schemas } from "../../lib/contract-schemas";
import { takenBelow } from "./taken-below";

/**
 * Says, for a floor, whether something of a follow's show is already taken or held below it.
 *
 * @param follow The follow, or undefined while none is read.
 * @returns The answer for a floor; always false for a film.
 */
export function useTakenBelow(follow: Schemas["Follow"] | undefined): (floor: string | null | undefined) => boolean {
  const rights = useRights();
  const queue = useAcquisitionQueue(currentWorld()).data;
  const show = follow?.kind === "show" ? follow : undefined;
  const ref = show === undefined ? null : mediaRefOf(show.ids, "show");
  const { data: files } = useQuery({
    ...mediaFilesQuery(ref ?? { provider: "tvdb", providerId: "" }),
    enabled: ref !== null && (show?.owned ?? 0) > 0 && rights.holds("library.read"),
  });
  return (floor) => show !== undefined && takenBelow(floor, show, everyCard(queue), files?.videos ?? []);
}
