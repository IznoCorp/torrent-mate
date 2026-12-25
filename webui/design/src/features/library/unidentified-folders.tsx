// THE LIBRARY FOLDERS NO PROVIDER ID NAMES — « Sans identité », one folded line above the listing.
//
// Every row of the listing is identified: that is what gives it a sheet, a poster and its acts. A
// folder the index holds with no id was therefore on no screen at all, while the System page counted
// it. It is listed here with the path that finds it on the disk, READ-ONLY: it has no sheet to open
// and no act the server could address (an act names a medium by its provider id).
//
// FOLDED, AND ABOVE. The listing pages without end (its foot is the sentinel that loads the next
// page), so anything under it is reached after the whole library. Above it, the section costs one
// line whatever the number of folders: the fold opens on a finger and writes nothing.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { Disclosure } from "../../ui/disclosure";
import { factDetail, factKey, factList, factName, factRow, factRowBody } from "../../ui/variants";
import type { UnidentifiedFolder } from "./queries";

/**
 * The folded section, or nothing when every folder is identified.
 *
 * @param props.folders The folders holding no provider id, as the listing serves them.
 * @returns The section.
 */
export function UnidentifiedFolders({ folders }: { folders: readonly UnidentifiedFolder[] }): ReactElement | null {
  const { t } = useTranslation();
  if (folders.length === 0) return null;
  return (
    <Disclosure
      data-part="library/unidentified"
      summary={t("screens.library.unidentifiedHeading", { count: folders.length })}
    >
      <p className={factDetail()}>{t("screens.library.unidentifiedNote")}</p>
      <ol className={factList()}>
        {folders.map((folder) => (
          <li className={factRow()} data-part="library/unidentified-folder" key={`${folder.kind}:${folder.path ?? folder.title}`}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>{folder.title}</span>
              <span className={factDetail()}>
                {t(folder.kind === "movie" ? "common.film" : "common.series")}
                {" · "}
                <span className={factKey()} data-part="library/unidentified-path">
                  {folder.path ?? t("screens.library.unidentifiedNoPath")}
                </span>
              </span>
            </div>
          </li>
        ))}
      </ol>
    </Disclosure>
  );
}
