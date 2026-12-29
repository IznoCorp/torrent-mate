// THE IDENTIFIERS SEVERAL LIBRARY FOLDERS HOLD — one folded line above the listing, drawn only when there is one.
//
// § 8: one identifier names one medium. Two folders under one are the same medium twice, or two media one of which
// was identified wrongly, and only the operator can tell: the folders are laid one under the other with what tells
// them apart — weight, quality, languages, the episodes only one of them holds, the seeding still owed — and each
// carries the two answers. The acts are `same-id-acts.ts`'.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { useFlights } from "../../lib/acts-in-flight";
import { sizeOf } from "../../lib/byte-size";
import { keptReason } from "../../lib/kept-reason";
import { Disclosure } from "../../ui/disclosure";
import { actionButton, factActions, factDetail, factList, factName, factRow, factRowBody, factValue, sectionHeading } from "../../ui/variants";
import {
  episodesMissingFrom, episodesNamed, keepable, mayReidentify, sameIdKey, SETTLING, useSameId, type SameIdFolder, type SameIdMedium,
} from "./same-id-acts";

/**
 * One folder: its facts, why it cannot go when it cannot, and the two answers.
 *
 * @param props.medium The medium several folders hold.
 * @param props.folder The folder.
 * @returns The row.
 */
function FolderRow({ medium, folder }: { medium: SameIdMedium; folder: SameIdFolder }): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const say = (key: string, options?: Record<string, string | number>) => t(`screens.library.sameId.${key}`, options);
  const held = useFlights().has(SETTLING);
  const alone = medium.folders.length === 1;
  const others = medium.folders.filter((one) => one !== folder);
  const onlyHere = alone ? [] : episodesMissingFrom([folder], others);
  const languages = (codes: string[]) => codes.map((code) => code.toUpperCase()).join(", ");
  const audio = [...folder.audioLanguages.map((code) => code.toUpperCase()), ...(folder.audioUnnamed ? [say("audioUnnamed")] : [])];
  const facts = [
    [
      say("videos", { count: folder.videos }),
      ...(folder.episodes.length > 0 ? [say("episodes", { count: folder.episodes.length })] : []),
      ...folder.resolutions, ...folder.codecs,
    ].join(" · "),
    [
      ...(audio.length > 0 ? [say("audio", { languages: audio.join(", ") })] : []),
      ...(folder.subtitleLanguages.length > 0 ? [say("subtitles", { languages: languages(folder.subtitleLanguages) })] : []),
    ].join(" · "),
    onlyHere.length > 0 ? say("onlyHere", { episodes: episodesNamed(onlyHere) }) : "",
    folder.otherFiles > 0 ? say("otherFiles", { count: folder.otherFiles }) : "",
    folder.block !== null ? say(`block.${folder.block}`) : "",
    folder.kept !== null && !alone
      ? say("kept", { reason: keptReason({ reason: folder.kept, owedUntil: folder.owedUntil, tracker: folder.tracker }) }) : "",
  ].filter((line) => line !== "");
  return (
    <li className={factRow()} data-part="library/same-id-folder">
      <div className={factRowBody()}>
        <span className={factName({ wraps: true })}>{`${folder.disk} · ${folder.folder}`}</span>
        <span className={factValue()}>{sizeOf(folder.sizeBytes)}</span>
        {facts.map((line) => <span className={factDetail()} key={line}>{line}</span>)}
        <div className={factDetail()}>
          <div className={factActions()}>
            <button type="button" className={actionButton({ kind: "panelAction", tone: "plain" })}
              data-same-id-keep={folder.id} data-same-id-medium={sameIdKey(medium)} disabled={held || !keepable(medium, folder)}>
              {say(alone ? "keepLast" : "keep")}
            </button>
            {alone || !mayReidentify(rights) ? null : (
              <button type="button" className={actionButton({ kind: "panelAction", tone: "plain" })}
                data-same-id-another={folder.id} data-same-id-medium={sameIdKey(medium)} disabled={held || folder.block !== null}>
                {say("another")}
              </button>
            )}
          </div>
        </div>
      </div>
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
