// WHAT THE FILED MEDIA STILL MISS: one folded line, then each medium with what it waits for and when.
//
// READ-ONLY: the hourly job asks again by itself. Each medium opens its sheet, which says the same.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { identityAttributes } from "../../lib/held-identity";
import { owedWords } from "../../lib/owed-words";
import { Disclosure } from "../../ui/disclosure";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, factActions, factDetail, factList, factName, factRow, factRowBody } from "../../ui/variants";
import { useOwedMedia } from "./queries";

/**
 * The folded section.
 *
 * @returns It; nothing while no medium misses anything, and the reason when the list could not be read.
 */
export function OwedSection(): ReactElement | null {
  const { t } = useTranslation();
  const { data, isError, error } = useOwedMedia();
  if (data === undefined) {
    return isError ? <SurfaceError subject={t("screens.maintenance.owed.errorSubject")} failure={error ?? undefined} /> : null;
  }
  if (data.media.length === 0) return null;
  return (
    <Disclosure data-part="maintenance/owed" summary={t("screens.maintenance.owed.heading", { count: data.media.length })}>
      <p className={factDetail()}>{t("screens.maintenance.owed.note")}</p>
      <ol className={factList()}>
        {data.media.map((medium) => (
          <li className={factRow()} data-part="maintenance/owed-medium" key={`${medium.kind}:${medium.ref.provider}:${medium.ref.providerId}`}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>
                {medium.year === null ? medium.title : `${medium.title} (${medium.year})`}
              </span>
              {medium.things.map((thing) => <span className={factDetail()} key={thing.kind}>{owedWords(thing)}</span>)}
              <div className={factDetail()}>
                <div className={factActions()}>
                  <button
                    type="button"
                    className={actionButton({ kind: "panelAction", tone: "plain" })}
                    data-mediasheet={medium.title}
                    {...identityAttributes({ [medium.ref.provider]: medium.ref.providerId }, medium.kind)}
                  >
                    {t("screens.maintenance.owed.sheet")}
                  </button>
                </div>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </Disclosure>
  );
}
