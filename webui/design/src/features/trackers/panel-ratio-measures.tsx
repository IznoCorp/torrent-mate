// The ratio module's measures, as blocks of a tracker's and a torrent's panel (form B).
//
// EACH BLOCK READS ITS OWN MEASURE. A producer reads the cache once, at the tap, and no page asks
// for these two reads: drawn by the producer, the first panel opened said nothing of them.
import { Fragment, type ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { registerBlock, rendererFor, type PanelDescriptor } from "../../ui/panel/contract";
import { countedBlocks, torrentYieldsKey, yieldBlocks, type RatioCosts, type TorrentYield } from "./ratio-measures";
import { RATIO_COSTS_KEY } from "../../lib/query-keys";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    /** What this environment took from a tracker. */
    countedDownloads: { tracker: string };
    /** What a torrent gave back; `left` for one that is no longer in the client. */
    torrentYield: { infoHash: string; shared: boolean; left: boolean };
  }
}

/**
 * Draws generic blocks inside a feature's own.
 *
 * @param props.blocks The blocks, in order.
 * @returns Them, as the panel draws them.
 */
function Blocks({ blocks }: { blocks: NonNullable<PanelDescriptor["blocs"]> }): ReactElement {
  return <>{blocks.map((block, index) => (block ? <Fragment key={index}>{rendererFor(block.type)?.(block)}</Fragment> : null))}</>;
}

/**
 * The counted downloads of this environment on one tracker.
 *
 * @param props.tracker The tracker's configured name.
 * @returns The blocks; nothing while the read has not answered.
 */
function CountedDownloadsBlock({ tracker }: { tracker: string }): ReactElement {
  const { data } = useQuery({ queryKey: RATIO_COSTS_KEY, queryFn: async () => read<RatioCosts>(RATIO_COSTS_KEY[0]) });
  return <Blocks blocks={countedBlocks(tracker, data)} />;
}

/**
 * What one torrent gave back for the room it takes.
 *
 * @param props.infoHash The torrent.
 * @param props.shared Whether its files are another torrent's too.
 * @param props.left Whether it left the client: one no sweep read then never will be, and says nothing.
 * @returns The blocks; nothing while the read has not answered.
 */
function TorrentYieldBlock({ infoHash, shared, left }: { infoHash: string; shared: boolean; left: boolean }): ReactElement {
  const { data } = useQuery({ queryKey: torrentYieldsKey, queryFn: async () => read<TorrentYield[]>(torrentYieldsKey[0]) });
  const given = data?.find((one) => one.infoHash === infoHash);
  return <Blocks blocks={data === undefined || (left && given === undefined) ? [] : yieldBlocks(given, shared)} />;
}

registerBlock("countedDownloads", (block) => <CountedDownloadsBlock tracker={block.tracker} />);
registerBlock("torrentYield", (block) => <TorrentYieldBlock infoHash={block.infoHash} shared={block.shared} left={block.left} />);
