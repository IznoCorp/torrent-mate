// What a correction moves out of a medium's folders, by name, before the choice is made.
//
// THE APPLICATION CANNOT TELL WHOSE THEY ARE: they bear the names it gives a sheet, an image or a trailer, and nothing
// proves it wrote them. A person may have. So they are named here first, none is deleted, and « Maintenance » gives
// them back.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { FolderIdentity } from "../../lib/library-identity";
import { refusalWords } from "../../lib/refusal";
import { Disclosure } from "../../ui/disclosure";
import { factDetail, factKey, factList, factName, factRow, factRowBody, qualityHint, ruleNote, sectionHeading } from "../../ui/variants";

/** One folder of the medium. */
type Folder = FolderIdentity["folders"][number];

/** The files named before the others are folded: a show has one for each episode. */
const NAMED = 5;

/** Why a folder cannot be corrected, by the refusal the act would get. */
const REFUSED: Record<NonNullable<Folder["standing"]>, string> = {
  disk_away: "library.disk_away",
  unreadable: "library.folder_unreadable",
};

/**
 * Whether a medium can be corrected now: each of its folders is there and readable.
 *
 * @param identity What was read of it.
 * @returns True when a choice can be made.
 */
export function canCorrect(identity: FolderIdentity): boolean {
  return identity.folders.every((folder) => folder.standing === null);
}

/** The files of one folder, each with what it is. */
function Files({ files }: { files: Folder["files"] }): ReactElement {
  const { t } = useTranslation();
  return (
    <ul className={factList()}>
      {files.map((file) => (
        <li className={factRow()} data-part="correction/file" key={file.name}>
          <div className={factRowBody()}>
            <span className={factName({ wraps: true })}><span className={factKey()}>{file.name}</span></span>
            <span className={factDetail()}>{t(`screens.resolution.former.part.${file.part}`)}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

/**
 * What the choice does to the medium's folders: the files that leave each, or why none can be corrected now.
 *
 * @param props.identity What was read of the medium.
 * @returns The section.
 */
export function CorrectionFiles({ identity }: { identity: FolderIdentity }): ReactElement {
  const { t } = useTranslation();
  const several = identity.folders.length > 1;
  const count = identity.folders.reduce((sum, folder) => sum + folder.files.length, 0);
  return (
    <section data-part="correction">
      {several ? <p className={ruleNote()} data-part="correction/several">
        {t("screens.resolution.former.several", { count: identity.folders.length })}
      </p> : null}
      {canCorrect(identity) ? <>
        {/* NO HEADING OVER NOTHING: « 0 fichier sera mis de côté » stood in bold over the sentence that says it. */}
        {count === 0 ? null : (
          <h3 className={sectionHeading()} data-part="heading">{t("screens.resolution.former.heading", { count })}</h3>
        )}
        <p className={qualityHint()}>{t(`screens.resolution.former.${count === 0 ? "none" : "note"}`)}</p>
      </> : null}
      {identity.folders.map((folder) => (
        <div key={folder.path} data-part="correction/folder">
          {several || folder.standing !== null ? <p className={factDetail()}>{folder.path}</p> : null}
          {folder.standing === null ? null : (
            <p className={ruleNote()} data-part="correction/standing">
              {refusalWords({ code: REFUSED[folder.standing], params: { disk: folder.disk } }, "refusals.internal")}
            </p>
          )}
          <Files files={folder.files.slice(0, folder.files.length > NAMED + 1 ? NAMED : undefined)} />
          {folder.files.length > NAMED + 1 ? (
            <Disclosure summary={t("screens.resolution.former.others", { count: folder.files.length - NAMED })}>
              <Files files={folder.files.slice(NAMED)} />
            </Disclosure>
          ) : null}
        </div>
      ))}
    </section>
  );
}
