// What a medium of the library is corrected from, and its correction.
//
// THE FILES ARE THE NAMES ITS FOLDER WOULD HAVE: the engine's fixtures hold no file beside a sheet, so the layer draws
// the ones the application names, and « Maintenance » lists them once a choice has moved them.
import { GET, POST, field, route } from "./shared";
import { decidedMedium, settleCorrection, type DecidedMedium } from "./decisions";
import { keepFormer } from "./quarantine";
import { holdersOf } from "./membership";
import { queueAct } from "./queued-acts";
import { mockState } from "../state";
import { refused, type MockRequest, type MockRoute } from "../router";
import type { Schemas } from "../../lib/contract-schemas";

type Folder = Schemas["FolderIdentity"]["folders"][number];

/** Where the layer's one library disk is. */
const DISK = "/disk1";

/** What a set-aside file weighs in the layer. */
const FILE_BYTES = 180_000;

const words = (request: MockRequest, name: string): string =>
  request.query.get(name) ?? (typeof field(request.body, name) === "string" ? String(field(request.body, name)) : "");

/** The medium a read or an act names, whatever names it. */
function mediumOf(request: MockRequest): DecidedMedium | ReturnType<typeof refused> {
  const [folder, decision] = [words(request, "folder"), words(request, "decisionId")];
  if (decision !== "")
    return decidedMedium(decision) ?? refused(409, "the decision's medium is not in the library", "decision.medium_gone");
  if (folder !== "") {
    const named = folder.split("/").pop() ?? folder;
    return { folder, kind: "movie", title: named.replace(/\s*\(\d{4}\)$/, ""), candidates: [] };
  }
  const ref = (field(request.body, "ref") ?? { provider: words(request, "provider"), providerId: words(request, "providerId") }) as Schemas["MediaRef"];
  const [row] = holdersOf(mockState().library, ref);
  if (row === undefined) return refused(404, "the library holds no folder of it", "media.not_found");
  return {
    folder: `${DISK}/${row.category}/${row.title}${row.year ? ` (${row.year})` : ""}`,
    current: [{ provider: ref.provider, id: Number(ref.providerId) }],
    kind: words(request, "kind") === "show" ? "show" : "movie", title: row.title, year: row.year, candidates: [],
  };
}

/** The files a medium's folder holds under the names the application gives. */
function filesOf({ kind, title }: DecidedMedium): Folder["files"] {
  return kind === "movie"
    ? [
        { name: `${title}.nfo`, part: "sheet" }, { name: `${title}-poster.jpg`, part: "poster" },
        { name: "fanart.jpg", part: "landscape" },
      ]
    : [
        { name: "tvshow.nfo", part: "sheet" }, { name: "poster.jpg", part: "poster" },
        { name: "fanart.jpg", part: "landscape" }, { name: "season01-poster.jpg", part: "season_poster" },
        ...[1, 2, 3].flatMap((episode): Folder["files"] => [
          { name: `Saison 01/S01E0${episode} - Episode ${episode}.nfo`, part: "episode_sheet" },
          { name: `Saison 01/S01E0${episode} - Episode ${episode}-thumb.jpg`, part: "episode_image" },
        ]),
      ];
}

/** Every route this subject answers. */
export function identityRoutes(): MockRoute[] {
  return [
    route("readFolderIdentity", GET, "/library/identity", (request) => {
      const medium = mediumOf(request);
      if (!("folder" in medium)) return medium;
      return {
        kind: medium.kind, title: medium.title, year: medium.year ?? null, seen: medium.folder, candidates: medium.candidates,
        providersAnswered: true, current: medium.current ?? [], folders: [{ path: medium.folder, disk: "disk1", files: filesOf(medium), standing: null }],
      };
    }),
    route("correctFolderIdentity", POST, "/library/identity", (request) => {
      const medium = mediumOf(request);
      if (!("folder" in medium)) return medium;
      if (field(request.body, "seen") !== medium.folder)
        return refused(409, "the files changed since they were shown", "library.folders_changed");
      const provider = words(request, "provider");
      if (medium.kind === "movie" && provider !== "tmdb") return refused(400, "a film is TMDB's", "request.invalid");
      const correct = () => {
        const files = filesOf(medium);
        settleCorrection(medium, {
          provider, providerId: Number(field(request.body, "providerId")), title: words(request, "title") || undefined,
          via: words(request, "via") === "search_override" ? "search_override" : "pick",
        });
        keepFormer({
          id: `kept-${medium.folder}`, title: medium.folder.split("/").pop() ?? medium.title, former: true, verticalTrailer: false, kept: null,
          origin: medium.folder.replace(`${DISK}/`, "disk1:"), setAsideAt: null, sizeBytes: files.length * FILE_BYTES,
          files: files.length, state: medium.folder,
        });
        return {};
      };
      // A RUN AT WORK: the choice is taken, its folder written once the run is over.
      const held = () => mockState().pipelineSince !== null;
      const queued = held();
      if (queued) {
        queueAct({
          verb: "correct_identity", title: medium.title, folder: medium.folder, subject: medium.folder, waitReason: "behind_run",
          ref: (field(request.body, "ref") as Schemas["MediaRef"] | undefined) ?? null, held, run: correct,
        });
      } else correct();
      return { corrected: 1, folders: 1, queued };
    }),
  ];
}
