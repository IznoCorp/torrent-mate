// WHAT THE FILED MEDIA STILL MISS, and the deleted ones Plex still lists: one folded line each, then each medium with
// what it waits for and when.
//
// READ-ONLY: the hourly job asks again by itself. Each medium opens its sheet; a deleted one
// does when its deletion names it.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { dayOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { owedWords, whenOf } from "../../lib/owed-words";
import { Disclosure } from "../../ui/disclosure";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, factActions, factDetail, factList, factName, factRow, factRowBody } from "../../ui/variants";
import { Opener } from "../../ui/opener";
import { useOwedMedia } from "./queries";
import { marksUnbroken } from "../../lib/unbroken";

/**
 * The two folded lists.
 *
 * @returns It; nothing while no medium misses anything, and the reason when the list could not be read.
 */
export function OwedSection(): ReactElement | null {
  const { t } = useTranslation();
  const { data, isError, error } = useOwedMedia();
  if (data === undefined) {
    return isError ? <SurfaceError subject={t("screens.maintenance.owed.errorSubject")} failure={error ?? undefined} /> : null;
  }
  return (
    <>
      <OwedMedia media={data.media} />
      <StillInPlex gone={data.stillInPlex} />
    </>
  );
}

/**
 * The media that miss something.
 *
 * @param media Them.
 * @returns The folded list, or nothing when there is none.
 */
function OwedMedia({ media }: { media: Schemas["OwedMedium"][] }): ReactElement | null {
  const { t } = useTranslation();
  if (media.length === 0) return null;
  return (
    <Disclosure data-part="maintenance/owed" summary={t("screens.maintenance.owed.heading", { count: media.length })}>
      <p className={factDetail()}>{t("screens.maintenance.owed.note")}</p>
      <ol className={factList()}>
        {media.map((medium) => (
          <li className={factRow()} data-part="maintenance/owed-medium" key={`${medium.kind}:${medium.ref.provider}:${medium.ref.providerId}`}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>
                {marksUnbroken(medium.year === null ? medium.title : `${medium.title} (${medium.year})`)}
              </span>
              {medium.things.map((thing) => <span className={factDetail()} key={thing.kind}>{owedWords(thing)}</span>)}
              <SheetButton title={medium.title} medium={medium} />
            </div>
          </li>
        ))}
      </ol>
    </Disclosure>
  );
}

/** The year a medium's folder ends with, which no title holds. */
const FOLDER_YEAR = / \(\d{4}\)$/;

/**
 * The way to a medium's sheet, by its provider's id.
 *
 * @param title Its title, which the sheet says until it is read.
 * @param medium Its identity.
 * @returns The button.
 */
function SheetButton({ title, medium }: { title: string; medium: Schemas["DeletedMedium"] }): ReactElement {
  const { t } = useTranslation();
  return (
    <div className={factDetail()}>
      <div className={factActions()}>
        <Opener
          className={actionButton({ kind: "panelAction", tone: "plain" })}
          data-mediasheet={title}
          {...sheetLinkAttributes({ [medium.ref.provider]: medium.ref.providerId }, medium.kind)}
        >
          {t("screens.maintenance.owed.sheet")}
        </Opener>
      </div>
    </div>
  );
}

/**
 * What was deleted and Plex still lists: a person who deleted a medium and sees it in Plex reads why here, and that
 * nothing is asked of them.
 *
 * @param gone Them.
 * @returns The folded list, or nothing when there is none.
 */
function StillInPlex({ gone }: { gone: Schemas["StillInPlex"][] }): ReactElement | null {
  const { t } = useTranslation();
  if (gone.length === 0) return null;
  return (
    <Disclosure data-part="maintenance/still-in-plex" summary={t("screens.maintenance.owed.stillInPlex.heading", { count: gone.length })}>
      <p className={factDetail()}>{t("screens.maintenance.owed.stillInPlex.note")}</p>
      <ol className={factList()}>
        {gone.map((one) => (
          <li className={factRow()} key={`${one.name}:${one.goneAt}`}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>{one.name}</span>
              <span className={factDetail()}>
                {t("screens.maintenance.owed.stillInPlex.gone", {
                  date: dayOf(one.goneAt),
                  cause: t(`screens.maintenance.owed.stillInPlex.cause.${one.cause}`),
                  when: whenOf(one.nextTryAt),
                })}
              </span>
              {one.medium === null ? null : (
                <SheetButton title={one.name.replace(FOLDER_YEAR, "")} medium={one.medium} />
              )}
            </div>
          </li>
        ))}
      </ol>
    </Disclosure>
  );
}
