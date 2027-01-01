// The panels of the two library rows that stand for a folder, not for a medium: one nothing identifies, and one of
// several holding the same identifier. Each leads with the acts its row held (the operator, 2027-01-01: no act on a
// card), then says what the row says, whole.
import i18next from "i18next";
import { heldRights } from "../../lib/account";
import { flightOf } from "../../lib/acts-in-flight";
import { sizeOf } from "../../lib/byte-size";
import { keptReason } from "../../lib/kept-reason";
import { sharedQueryClient } from "../../lib/query-client";
import { LIBRARY_ITEMS_KEY } from "../../lib/query-keys";
import { isOpenAct, lineWords, queuedActsQuery, type QueuedAct } from "../../lib/queued-acts";
import { registerProducer, type Action, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import type { LibraryPage, UnidentifiedFolder } from "./queries";
import {
  episodesMissingFrom, episodesNamed, keepable, mayReidentify, sameIdKey, sameIdQuery, SETTLING,
  type SameIdFolder, type SameIdMedium,
} from "./same-id-acts";

/** The folders with no identity the listings held serve. */
function unidentifiedHeld(): UnidentifiedFolder[] {
  return (sharedQueryClient?.getQueriesData<{ pages?: LibraryPage[] }>({ queryKey: LIBRARY_ITEMS_KEY }) ?? [])
    .flatMap(([, listing]) => (listing?.pages ?? []).flatMap((page) => page.unidentified ?? []));
}

/**
 * The panel of a folder nothing identifies.
 *
 * @param path Its path, which alone names it.
 * @param folders The folders with no identity.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null once the folder is no longer among them.
 */
export function unidentifiedPanel(
  path: string, folders: readonly UnidentifiedFolder[], cache: PanelCache,
): PanelDescriptor | null {
  const folder = folders.find((one) => one.path === path);
  if (folder === undefined) return null;
  const asked = cache.held<{ acts: QueuedAct[] }>(queuedActsQuery.queryKey)?.acts
    .find((act) => act.folder === path && isOpenAct(act));
  const standing = asked ? lineWords(asked)
    : folder.diskAway ? i18next.t("screens.library.unidentifiedAway", { disk: folder.disk }) : null;
  return {
    title: folder.title,
    meta: `${i18next.t(folder.kind === "movie" ? "common.film" : "common.series")} · ${path}`,
    blocs: [
      standing !== null ? { type: "note", text: standing }
        : heldRights().holds("pipeline.control") ? {
          type: "actions",
          actions: [{ text: i18next.t("screens.library.unidentifiedAct"), ton: "primary", target: { "library-identify": path } }],
        } : null,
      { type: "note", text: i18next.t("screens.library.unidentifiedNote") },
    ],
  };
}

/**
 * What tells a folder from the others under its identifier, a line a subject.
 *
 * @param medium The medium several folders hold.
 * @param folder The folder.
 * @returns The lines, none empty.
 */
export function sameIdFacts(medium: SameIdMedium, folder: SameIdFolder): string[] {
  const say = (key: string, options?: Record<string, string | number>) => i18next.t(`screens.library.sameId.${key}`, options);
  const alone = medium.folders.length === 1;
  const onlyHere = alone ? [] : episodesMissingFrom([folder], medium.folders.filter((one) => one !== folder));
  const audio = [...folder.audioLanguages.map((code) => code.toUpperCase()), ...(folder.audioUnnamed ? [say("audioUnnamed")] : [])];
  const subtitles = folder.subtitleLanguages.map((code) => code.toUpperCase());
  return [
    [
      say("videos", { count: folder.videos }),
      ...(folder.episodes.length > 0 ? [say("episodes", { count: folder.episodes.length })] : []),
      ...folder.resolutions, ...folder.codecs,
    ].join(" · "),
    [
      ...(audio.length > 0 ? [say("audio", { languages: audio.join(", ") })] : []),
      ...(subtitles.length > 0 ? [say("subtitles", { languages: subtitles.join(", ") })] : []),
    ].join(" · "),
    onlyHere.length > 0 ? say("onlyHere", { episodes: episodesNamed(onlyHere) }) : "",
    folder.otherFiles > 0 ? say("otherFiles", { count: folder.otherFiles }) : "",
    folder.block !== null ? say(`block.${folder.block}`) : "",
    folder.kept !== null && !alone
      ? say("kept", { reason: keptReason({ reason: folder.kept, owedUntil: folder.owedUntil, tracker: folder.tracker }) }) : "",
  ].filter((line) => line !== "");
}

/**
 * The panel of one of the folders an identifier names: its two answers, then its facts.
 *
 * @param subject The medium's key, then the folder's id.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null once the folder is no longer among them.
 */
function sameIdPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const cut = subject.indexOf("/");
  const medium = cache.held<SameIdMedium[]>(sameIdQuery.queryKey)?.find((one) => sameIdKey(one) === subject.slice(0, cut));
  const folder = medium?.folders.find((one) => one.id === subject.slice(cut + 1));
  if (medium === undefined || folder === undefined) return null;
  const say = (key: string) => i18next.t(`screens.library.sameId.${key}`);
  const out = flightOf(SETTLING) !== undefined;
  const alone = medium.folders.length === 1;
  const named = { "same-id-medium": sameIdKey(medium) };
  const answers: Action[] = [
    { text: say(alone ? "keepLast" : "keep"), desactive: out || !keepable(medium, folder), target: { "same-id-keep": folder.id, ...named } },
    ...(alone || !mayReidentify(heldRights()) ? []
      : [{ text: say("another"), desactive: out || folder.block !== null, target: { "same-id-another": folder.id, ...named } }]),
  ];
  return {
    title: medium.title,
    meta: `${folder.disk} · ${folder.folder} · ${sizeOf(folder.sizeBytes)}`,
    blocs: [{ type: "actions", actions: answers }, ...sameIdFacts(medium, folder).map((text) => ({ type: "note" as const, text }))],
  };
}

registerProducer("unidentified", {
  followsEvents: true,
  produce: (path, cache) => unidentifiedPanel(path, unidentifiedHeld(), cache),
  needs: [queuedActsQuery],
});

registerProducer("same-id", { followsEvents: true, produce: sameIdPanel, needs: [sameIdQuery] });
