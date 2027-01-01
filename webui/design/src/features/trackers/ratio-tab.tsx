// The « RWK » tab (the Ratio Warm Keeper): the torrents kept for the ratio alone, and the room they may take.
//
// A MODULE OF ITS OWN (operator, 2026-12-31): these torrents are drawn here and nowhere else — not among the
// « Torrents », not in a follow — and each environment lists its own. THE CEILING IS ONE FOR ALL: every tracker and
// every environment sharing the disk, so what the others take is said as one figure.
//
// WHAT IT IS FOR AND DOES NOW COMES FIRST, then its room, its trackers, the torrents it keeps and its last pass: the
// pass lists many releases, and what RWK holds is what one comes to see.
// UNKNOWN IS SAID, never drawn as 0: « 0 » would read as room left.
import { useEffect, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { sizeOf } from "../../lib/byte-size";
import { useRights } from "../../lib/account";
import { fileName, savedFile } from "../../lib/setting-files";
import { toast } from "../../lib/shell-doors";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { Markup, emptyNoteMarkup } from "../../ui/markup";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { emptyNote, factList, guidance, qualityHint, section, sectionHeading } from "../../ui/variants";
import {
  alertOf, useDownloads, useObligations, useSettingsCatalogue, useTrackers, type Download, type Setting,
} from "./queries";
import type { TorrentYield } from "./ratio-measures";
import { RatioMode } from "./ratio-mode";
import { RatioPassView } from "./ratio-pass";
import { useRatioKeeper, useRatioPass, useYields, type RatioKeeper } from "./ratio-reads";
import { RatioTrackers } from "./ratio-trackers";
import { isUnfinished, owesNothing, unfinished } from "./ratio-unfinished";
import { settledTake } from "./ratio-verbs";
import { ClientAway, TorrentCards } from "./torrents-tab";
import { ratioTorrents } from "./torrents-in-view";

export type { RatioKeeper };

type Say = (key: string, values?: Record<string, unknown>) => string;

/**
 * The way to one of RWK's settings: its panel where a save can write it, the file's name where none can.
 * NONE FOR AN ACCOUNT THAT MAY NOT CHANGE IT: it reads the figure, and is invited to nothing.
 *
 * @param key The setting's key.
 * @param settings The catalogue's settings, or undefined while unread.
 * @param writable Whether the account may change a setting.
 * @param say The tab's words.
 * @returns The row's target and the words under it.
 */
function wayTo(
  key: string, settings: readonly Setting[] | undefined, writable: boolean, say: Say,
): { target?: Record<string, string>; words?: string } {
  const setting = settings?.find((one) => one.key === key);
  if (setting === undefined || !writable) return {};
  return savedFile(setting.file)
    ? { target: { bound: `${setting.file}:${setting.key}` }, words: say("edit") }
    : { words: say("byHand", { file: fileName(setting.file) }) };
}

/**
 * The rows saying the room and its bounds.
 *
 * @param keeper RWK's answer.
 * @param settings The catalogue's settings, or undefined while unread.
 * @param writable Whether the account may change a setting.
 * @param say The tab's words.
 * @returns The rows, in the order they are read.
 */
export function roomRows(
  keeper: RatioKeeper, settings: readonly Setting[] | undefined, writable: boolean, say: Say,
): FactRow[] {
  const used = keeper.usedBytes;
  const full = used !== null && used >= keeper.ceilingBytes;
  const short = keeper.freeSpaceBytes !== null && keeper.freeSpaceBytes < keeper.freeSpaceFloorBytes;
  const row = (fact: string, key: string, value: string, more: string[] = []): FactRow => {
    const way = wayTo(key, settings, writable, say);
    return {
      fact, label: say(fact), value, target: way.target,
      secondaryLine: [...more, ...(way.words === undefined ? [] : [way.words])].join(" · ") || undefined,
    };
  };
  const others = keeper.othersBytes ?? 0;
  return [
    {
      fact: "used", label: say("used"),
      value: used === null ? say("unknown") : say("usedOf", { used: sizeOf(used), ceiling: sizeOf(keeper.ceilingBytes) }),
      tone: full ? "warning" : undefined,
      secondaryLine: used === null ? say("unknownWhy") : full ? say("full")
        : others > 0 ? say("others", { size: sizeOf(others) }) : undefined,
    },
    row("ceiling", "rwk.disk_ceiling_gb", sizeOf(keeper.ceilingBytes), [say("ceilingScope")]),
    row("floor", "rwk.free_space_floor_gb", sizeOf(keeper.freeSpaceFloorBytes), [
      keeper.freeSpaceBytes === null ? say(keeper.folderSet ? "freeUnread" : "freeNoFolder")
        : say(short ? "freeShort" : "free", { size: sizeOf(keeper.freeSpaceBytes) }),
    ]),
    row("folder", "rwk.download_dir", say(keeper.folderSet ? "folderSet" : "folderUnset")),
    {
      fact: "tag", label: say("tag"), value: keeper.tag ?? say("tagUnset"),
      secondaryLine: say(keeper.tag === null ? "tagUnsetWhy" : "tagWhy"),
    },
  ];
}

/**
 * The torrents whose obligation is met, those that sent the least first: what can go when the room is full.
 *
 * @param entries RWK's torrents.
 * @param yields What each torrent gave back, or undefined while unread.
 * @returns They, an unmeasured one after every measured one: unmeasured is not « sent nothing ».
 */
export function removable(entries: readonly Download[], yields: readonly TorrentYield[] | undefined): Download[] {
  const sent = (entry: Download) =>
    yields?.find((one) => one.infoHash === entry.infoHash)?.recent?.uploadedBytes ?? Number.POSITIVE_INFINITY;
  return entries.filter((entry) => !isUnfinished(entry) && owesNothing(entry))
    .sort((one, other) => sent(one) - sent(other) || 0);
}

/**
 * The « RWK » tab.
 *
 * @returns The mode, the room, the trackers, the last pass and the torrents; while the reads are in flight, their
 *     skeletons; when one failed, the failure.
 */
export function RatioTab(): ReactElement {
  const { t } = useTranslation();
  const say: Say = (key, values = {}) => t(`screens.rwk.${key}`, values);
  const keeperRead = useRatioKeeper();
  const passRead = useRatioPass();
  const { data: yields } = useYields();
  const downloadsRead = useDownloads();
  const obligationsRead = useObligations();
  const { data: trackers } = useTrackers();
  const { settings } = useSettingsCatalogue();
  const rights = useRights();
  const pilot = rights.holds("trackers.control");
  const writer = rights.holds("configuration.write");
  const pass = passRead.data;
  // A TAKE ASKED FROM HERE says its outcome when the engine has settled it.
  useEffect(() => {
    const outcome = pass === undefined ? null : settledTake(pass);
    if (outcome !== null) toast?.show({ message: outcome });
  }, [pass]);
  const reads = [keeperRead, downloadsRead, obligationsRead];
  const failed = reads.find((one) => one.isError);
  if (failed !== undefined) {
    return <SurfaceError
        subject={say("errorSubject")}
        failure={failed.error ?? undefined}
        onRetry={() => reads.forEach((one) => void one.refetch())}
      />;
  }
  const keeper = keeperRead.data;
  const downloads = downloadsRead.data;
  const obligations = obligationsRead.data;
  if (!keeper || !downloads || !obligations) return <Skeletons count={3} shape="card" />;
  const entries = ratioTorrents(downloads.downloads);
  const full = keeper.usedBytes !== null && keeper.usedBytes >= keeper.ceilingBytes;
  const done = full ? removable(entries, yields) : [];
  const alert = alertOf(trackers ?? [], downloads.downloads, obligations.items);
  const cards = (list: Download[]) => (
    <TorrentCards entries={list} obligations={obligations.items} trackers={trackers ?? []} alert={alert} />
  );
  const arriving = unfinished(entries);
  const rest = entries.filter((entry) => !done.includes(entry) && !arriving.includes(entry));
  return (
    <>
      <p className={guidance()} data-part="rwk/about">{say("about")}</p>
      <RatioMode keeper={keeper} pass={pass} settings={settings} pilot={pilot} writer={writer} />
      <section className={section()}>
        <h2 className={sectionHeading()}>{t("screens.rwk.roomTitle")}</h2>
        <ol className={factList()} data-part="rwk/room"><FactRows rows={roomRows(keeper, settings, writer, say)} /></ol>
      </section>
      <section className={section()}>
        <h2 className={sectionHeading()}>{t("screens.rwk.trackersTitle")}</h2>
        <RatioTrackers keeper={keeper} entries={downloads.clientAvailable ? entries : null} yields={yields}
          settings={settings} pilot={pilot} writer={writer} />
      </section>
      {!downloads.clientAvailable ? <ClientAway off={downloads.clientOff} />
        : entries.length === 0 ? (
          <Markup className={emptyNote()} data-part="empty-state" html={emptyNoteMarkup(say("empty"), say("emptyBody"))} />
        ) : (
          <>
            {!full ? null : (
              <section className={section()} data-part="rwk/full">
                <h2 className={sectionHeading()}>{t("screens.rwk.fullTitle")}</h2>
                <p className={qualityHint()}>
                  {done.length === 0 ? t(arriving.length === 0 ? "screens.rwk.fullNone" : "screens.rwk.fullUnfinished")
                    : [t("screens.rwk.fullBody"), ...(pilot ? [t("screens.rwk.removeHint")] : [])].join(" ")}
                </p>
                {done.length === 0 ? null : cards(done)}
              </section>
            )}
            {arriving.length === 0 ? null : (
              <section className={section()} data-part="rwk/unfinished">
                <h2 className={sectionHeading()}>{t("screens.rwk.unfinishedTitle")}</h2>
                <p className={qualityHint()}>
                  {[t("screens.rwk.unfinishedBody"), ...(pilot ? [t("screens.rwk.removeHint")] : [])].join(" ")}
                </p>
                {cards(arriving)}
              </section>
            )}
            {rest.length === 0 ? null : (
              <section className={section()} data-part="rwk/torrents">
                <h2 className={sectionHeading()}>
                  {t(done.length === 0 ? "screens.rwk.keptTitle" : "screens.rwk.fullOthers")}
                </h2>
                {cards(rest)}
              </section>
            )}
          </>
        )}
      <section className={section()}>
        <h2 className={sectionHeading()}>{t("screens.rwk.lastTitle")}</h2>
        {passRead.isError ? (
          <div data-part="rwk/last-error">
            <SurfaceError subject={t("screens.rwk.lastErrorSubject")} failure={passRead.error ?? undefined}
              onRetry={() => void passRead.refetch()} />
          </div>
        ) : pass === undefined ? <Skeletons count={2} shape="card" />
          : <RatioPassView keeper={keeper} state={pass} pilot={pilot} />}
      </section>
    </>
  );
}
