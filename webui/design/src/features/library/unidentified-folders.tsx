// THE LIBRARY FOLDERS NO PROVIDER ID NAMES — « Sans identité », one folded line above the listing.
//
// Every row of the listing is identified: that is what gives it a sheet, a poster and its acts. A
// folder the index holds with no id was therefore on no screen at all, while the System page counted
// it, and one a scan could not index, having no id to index it by, was counted nowhere. Each is listed
// here with the path that finds it on the disk, and « Identifier » says what it is: it has no sheet to
// open, and every other act names a medium by its provider id.
//
// FOLDED, AND ABOVE. The listing pages without end (its foot is the sentinel that loads the next
// page), so anything under it is reached after the whole library. Above it, the section costs one
// line whatever the number of folders: the fold opens on a finger and writes nothing.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { isOpenAct, lineWords, useQueuedActs } from "../../lib/queued-acts";
import { Disclosure } from "../../ui/disclosure";
import { actionButton, factDetail, factKey, factList, factName, factRow, factRowBody } from "../../ui/variants";
import type { UnidentifiedFolder } from "./queries";

/**
 * The folded section, or nothing when every folder is identified.
 *
 * @param props.folders The folders holding no provider id, as the listing serves them.
 * @returns The section.
 */
export function UnidentifiedFolders({ folders }: { folders: readonly UnidentifiedFolder[] }): ReactElement | null {
  const { t } = useTranslation();
  const mayIdentify = useRights().holds("pipeline.control");
  const { data: queue } = useQueuedActs();
  if (folders.length === 0) return null;
  return (
    <Disclosure
      data-part="library/unidentified"
      summary={t("screens.library.unidentifiedHeading", { count: folders.length })}
    >
      <p className={factDetail()}>{t("screens.library.unidentifiedNote")}</p>
      <ol className={factList()}>
        {folders.map((folder, index) => {
          // ITS IDENTIFICATION ASKED ALREADY, waiting or under way: said in place of the button, which would be refused.
          const asked = queue?.acts.find((act) => act.folder !== null && act.folder === folder.path && isOpenAct(act));
          return (
            <li className={factRow()} data-part="library/unidentified-folder" key={`${folder.kind}:${folder.path ?? `${folder.title}:${index}`}`}>
              <div className={factRowBody()}>
                <span className={factName({ wraps: true })}>{folder.title}</span>
                <span className={factDetail()}>
                  {t(folder.kind === "movie" ? "common.film" : "common.series")}
                  {/* A READER WHO CANNOT ACT ON THE FOLDER IS SERVED NO PATH: none is said, not « aucun chemin ». */}
                  {folder.path === null && !mayIdentify ? null : (<>
                    {" · "}
                    <span className={factKey()} data-part="library/unidentified-path">
                      {folder.path ?? t("screens.library.unidentifiedNoPath")}
                    </span>
                  </>)}
                </span>
                {folder.diskAway || asked ? (
                  <span className={factDetail()} data-part="library/unidentified-standing">
                    {asked ? lineWords(asked) : t("screens.library.unidentifiedAway", { disk: folder.disk })}
                  </span>
                ) : mayIdentify && folder.path !== null ? (
                  <button type="button" className={actionButton({ kind: "cardFoot" })} data-part="library/identify"
                    data-library-identify={folder.path}
                    aria-label={t("screens.library.unidentifiedActOf", { title: folder.title })}>
                    {t("screens.library.unidentifiedAct")}
                  </button>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
    </Disclosure>
  );
}
