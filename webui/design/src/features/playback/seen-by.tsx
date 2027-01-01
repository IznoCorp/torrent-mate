// « Vu par », on a medium's sheet: who watched it, where they stand, and when. Composed by the sheet's route, as the
// trackers' block is; drawn to whoever may see who watches what, and to nobody else.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { factDetail, factList, factName, factRow, factRowBody, factValue, guidance, sectionHeading } from "../../ui/variants";
import { Face } from "./parts";
import { viewersQuery } from "./queries";
import { codeOf, dateOf, nameOf } from "./words";

/** Where one person stands, under their name. */
function whereOf(one: Schemas["MediumPerson"], film: boolean, t: ReturnType<typeof useTranslation>["t"]): string {
  const code = codeOf(one.lastSeason, one.lastEpisode);
  if (one.playing) return code ? t("screens.playback.nowOn", { code }) : t("screens.playback.nowFilm");
  const date = dateOf(one.lastAt);
  return !film && code ? t("screens.playback.lastOn", { code, date }) : t("screens.playback.lastDate", { date });
}

/**
 * The block.
 *
 * @param props.provider The medium's provider.
 * @param props.id Its id there.
 * @param props.kind Film or show, once known.
 * @param props.total How many episodes of the show have aired, once the sheet knows.
 * @returns The block, or nothing for an account without « playback.view ».
 */
export function SeenBy({ provider, id, kind, total }: {
  provider: string;
  id: string;
  kind: "movie" | "show" | null;
  total?: number | null;
}): ReactElement | null {
  const rights = useRights();
  return rights.holds("playback.view") && kind !== null
    ? <Viewers provider={provider} id={id} kind={kind} total={total} /> : null;
}

function Viewers({ provider, id, kind, total }: {
  provider: string;
  id: string;
  kind: "movie" | "show";
  total?: number | null;
}): ReactElement {
  const { t } = useTranslation();
  const read = useQuery(viewersQuery(provider, id, kind));
  const film = kind === "movie";
  // THE SHEET'S FIGURE, and where it has none the read's own.
  const known = total ?? read.data?.episodes;
  return (
    <div className="flex flex-col gap-4" data-part="playback/seen-by">
      <h2 className={sectionHeading()} data-part="heading">{t("screens.playback.seenBy")}</h2>
      {read.isError && !read.data ? (
        <SurfaceError subject={t("screens.playback.viewersSubject")} failure={read.error} onRetry={() => void read.refetch()} />
      ) : !read.data ? <Reading count={1} /> : read.data.people.length === 0 ? (
        <p className={guidance()} data-part="playback/nobody">{t("screens.playback.seenByNone")}</p>
      ) : (
        <ol className={factList()}>
          {read.data.people.map((one) => (
            <li className={`${factRow({})} flex items-center px-5 [&>:last-child]:whitespace-nowrap`} data-part="playback/viewer" key={one.person.id}>
              <Face person={one.person} />
              <span className={factRowBody()}>
                <span className={factName()}>{nameOf(one.person)}</span>
                <span className={factDetail()}>{whereOf(one, film, t)}</span>
              </span>
              <span className={`${factValue({})} flex-none whitespace-nowrap`} data-part="playback/seen">
                {film
                  ? t(`screens.playback.${one.finished ? "seenFilm" : "startedFilm"}`)
                  : known && known >= (one.episodes ?? 0)
                    ? t("screens.playback.seenOf", { count: one.episodes ?? 0, total: known })
                    : t("screens.playback.episodes", { count: one.episodes ?? 0 })}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
