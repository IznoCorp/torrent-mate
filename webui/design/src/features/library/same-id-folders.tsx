// THE IDENTIFIERS SEVERAL LIBRARY FOLDERS HOLD — one folded line above the listing, drawn only when there is one.
//
// § 8: one identifier names one medium. Two folders under one are the same medium twice, or two media one of which
// was identified wrongly, and only the operator can tell: the folders are laid one under the other with what tells
// them apart — weight, quality, languages, the episodes only one of them holds, the seeding still owed — and each
// opens the panel of its two answers (`panel-folders.ts`). The acts are `same-id-acts.ts`'.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { sizeOf } from "../../lib/byte-size";
import { Disclosure } from "../../ui/disclosure";
import { factDetail, factList, factName, factRow, factRowBody, factValue, sectionHeading } from "../../ui/variants";
import { sameIdFacts } from "./panel-folders";
import { sameIdKey, useSameId, type SameIdFolder, type SameIdMedium } from "./same-id-acts";

/**
 * One folder: its facts, and why it cannot go when it cannot. It opens the panel its two answers lead.
 *
 * @param props.medium The medium several folders hold.
 * @param props.folder The folder.
 * @returns The row.
 */
function FolderRow({ medium, folder }: { medium: SameIdMedium; folder: SameIdFolder }): ReactElement {
  return (
    <li className={factRow()} data-part="library/same-id-folder">
      <button type="button" className={factRowBody({ withTarget: true })} data-panel={`same-id:${sameIdKey(medium)}/${folder.id}`}>
        <span className={factName({ wraps: true })}>{`${folder.disk} · ${folder.folder}`}</span>
        <span className={factValue()}>{sizeOf(folder.sizeBytes)}</span>
        {sameIdFacts(medium, folder).map((line) => <span className={factDetail()} key={line}>{line}</span>)}
      </button>
    </li>
  );
}

/**
 * The folded section, or nothing when every identifier names one folder.
 *
 * @returns The section.
 */
export function SameIdFolders(): ReactElement | null {
  const { t } = useTranslation();
  const { data: media = [] } = useSameId();
  if (media.length === 0) return null;
  return (
    <Disclosure data-part="library/same-id" summary={t("screens.library.sameId.heading", { count: media.length })}>
      <p className={factDetail()}>{t("screens.library.sameId.note")}</p>
      {media.map((medium) => (
        <section key={sameIdKey(medium)} data-part="library/same-id-medium" className="flex flex-col gap-3 mt-5">
          <h3 className={sectionHeading()}>
            {`${medium.title} · ${medium.ref.provider.toUpperCase()} ${medium.ref.providerId}`}
          </h3>
          {medium.emptyEntries > 0
            ? <p className={factDetail()}>{t("screens.library.sameId.emptyEntries", { count: medium.emptyEntries })}</p> : null}
          <ol className={factList()}>
            {medium.folders.map((folder) => <FolderRow key={folder.id} medium={medium} folder={folder} />)}
          </ol>
        </section>
      ))}
    </Disclosure>
  );
}
