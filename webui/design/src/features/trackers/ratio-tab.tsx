// The « RWK » tab (the Ratio Warm Keeper): the torrents kept for the ratio alone, and the room they may take.
//
// A MODULE OF ITS OWN (operator, 2026-12-31): these torrents are drawn here and nowhere else — not among the
// « Torrents », not in a follow — and each environment lists its own. THE CEILING IS ONE FOR ALL: every tracker and
// every environment sharing the disk, so what the others take is said as one figure.
//
// NOTHING DOWNLOADS YET, and the tab says so first: no switch is drawn that would start nothing.
// UNKNOWN IS SAID, never drawn as 0: « 0 » would read as room left.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { sizeOf } from "../../lib/byte-size";
import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { RATIO_KEEPER_KEY, YIELDS_KEY } from "../../lib/query-keys";
import { fileName, savedFile } from "../../lib/setting-files";
import { trackerName } from "../../lib/tracker-name";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { Markup, emptyNoteMarkup } from "../../ui/markup";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { emptyNote, factList, guidance } from "../../ui/variants";
import {
  alertOf, useDownloads, useObligations, useSettingsCatalogue, useTrackers, type Download, type Setting,
} from "./queries";
import type { TorrentYield } from "./ratio-measures";
import { ClientAway, TorrentCards } from "./torrents-tab";
import { ratioTorrents } from "./torrents-in-view";

/** The room RWK takes, and its bounds. */
export type RatioKeeper = Schemas["RatioKeeper"];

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
 * What RWK holds on each tracker: how many torrents, their size, what they sent lately and what is still owed.
 *
 * @param entries Its torrents.
 * @param yields What each torrent gave back, or undefined while unread.
 * @param say The tab's words.
 * @returns One row per tracker, by name; a torrent on no configured tracker is under the last.
 */
export function trackerRows(entries: readonly Download[], yields: readonly TorrentYield[] | undefined, say: Say): FactRow[] {
  const names = [...new Set(entries.map((entry) => entry.tracker))]
    .sort((one, other) => (one === null ? 1 : other === null ? -1 : one.localeCompare(other)));
  return names.map((name) => {
    const own = entries.filter((entry) => entry.tracker === name);
    const measured = own.flatMap((entry) => yields?.find((one) => one.infoHash === entry.infoHash)?.recent ?? []);
    const over = own.filter((entry) => entry.deadlineState === "met" || entry.deadlineState === "released").length;
    return {
      fact: `tracker:${name ?? ""}`,
      label: name === null ? say("noTracker") : trackerName(name),
      value: say("held", { count: own.length, size: sizeOf(own.reduce((sum, entry) => sum + entry.sizeBytes, 0)) }),
      secondaryLine: [
        measured.length === 0 ? say("sentUnknown")
          : say("sent", { count: measured.length, size: sizeOf(measured.reduce((sum, one) => sum + one.uploadedBytes, 0)) }),
        over === own.length ? say("nothingOwed") : say("owed", { count: own.length - over }),
      ].join(" · "),
    };
  });
}

/**
 * The « RWK » tab.
 *
 * @returns The room, what each tracker holds and the torrents; while the reads are in flight, their skeletons; when one
 *     failed, the failure.
 */
export function RatioTab(): ReactElement {
  const { t } = useTranslation();
  const say: Say = (key, values = {}) => t(`screens.rwk.${key}`, values);
  const keeperRead = useQuery({ queryKey: RATIO_KEEPER_KEY, queryFn: async () => read<RatioKeeper>(RATIO_KEEPER_KEY[0]) });
  const { data: yields } = useQuery({ queryKey: YIELDS_KEY, queryFn: async () => read<TorrentYield[]>(YIELDS_KEY[0]) });
  const downloadsRead = useDownloads();
  const obligationsRead = useObligations();
  const { data: trackers } = useTrackers();
  const { settings } = useSettingsCatalogue();
  const writable = useRights().holds("configuration.write");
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
  return (
    <>
      <p className={guidance()} data-part="rwk/state">{say("notDownloading")}</p>
      <ol className={factList()} data-part="rwk/room"><FactRows rows={roomRows(keeper, settings, writable, say)} /></ol>
      {!downloads.clientAvailable ? <ClientAway off={downloads.clientOff} />
        : entries.length === 0 ? (
          <Markup className={emptyNote()} data-part="empty-state" html={emptyNoteMarkup(say("empty"), say("emptyBody"))} />
        ) : (
          <>
            <ol className={factList()} data-part="rwk/trackers"><FactRows rows={trackerRows(entries, yields, say)} /></ol>
            <TorrentCards entries={entries} obligations={obligations.items} trackers={trackers ?? []}
              alert={alertOf(trackers ?? [], downloads.downloads, obligations.items)} />
          </>
        )}
    </>
  );
}
