// THE STUDY'S TABLE of follows — direction C, this branch only.
import { useState, type ReactElement } from "react";
import { PosterArtwork } from "../../ui/poster";
import { Chip } from "../../ui/chip";
import type { ChipTone } from "../../ui/variants";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { dayOf } from "../../lib/clock";
import { mediumAddress } from "../../lib/medium-address";
import { STATUS_TONE, askSentence, followFigures, followStatusLabel, followYear, nextEpisodeDay, shownStatus } from "./follow-vocabulary";
import type { Follow } from "./types";

type Column = { id: string; label: string; of?: (follow: Follow) => string | number; className?: string };
const COLUMNS: Column[] = [
  { id: "title", label: "Titre", of: (one) => one.title },
  { id: "status", label: "État", of: (one) => followStatusLabel(one) },
  { id: "held", label: "Épisodes", of: (one) => one.owned ?? 0, className: "num" },
  { id: "next", label: "Prochain épisode", of: (one) => one.nextAirDate ?? "9" },
  { id: "why", label: "Dernière recherche" },
  { id: "searches", label: "Recherches", of: (one) => one.searches ?? 0, className: "num far" },
  { id: "since", label: "Suivi depuis", of: (one) => one.addedAt ?? 0, className: "far" },
];

/** The follows as a table whose columns sort and whose rows are ticked. */
export function StudyTable({ follows, nextSearchAt }: { follows: Follow[]; nextSearchAt: string | null | undefined }): ReactElement {
  const { icons } = useEngineDrawing();
  const [sort, setSort] = useState({ id: "", up: true });
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
  const column = COLUMNS.find((one) => one.id === sort.id);
  const rows = column?.of === undefined ? follows : [...follows].sort((a, b) => {
    const [x, y] = [column.of!(a), column.of!(b)];
    return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "fr")) * (sort.up ? 1 : -1);
  });
  const toggle = (title: string) => setTicked((held) => {
    const next = new Set(held);
    if (!next.delete(title)) next.add(title);
    return next;
  });
  return (
    <>
      {ticked.size === 0 ? null : (
        <div className="study-bulk">
          <span>{ticked.size} {ticked.size > 1 ? "suivis choisis" : "suivi choisi"}</span>
          <button>Rechercher</button><button>Mettre en pause</button><button>Ne plus suivre</button>
        </div>
      )}
      <table className="study-table">
        <thead><tr>
          <th className="tick"></th>
          {COLUMNS.map((one) => (
            <th key={one.id} className={one.className} aria-sort={sort.id === one.id ? (sort.up ? "ascending" : "descending") : undefined}>
              <button onClick={() => setSort({ id: one.id, up: sort.id === one.id ? !sort.up : true })}>
                {one.label}{sort.id === one.id ? (sort.up ? " ↑" : " ↓") : ""}
              </button>
            </th>
          ))}
        </tr></thead>
        <tbody>{rows.map((one) => (
          <tr key={one.title} data-ticked={ticked.has(one.title) || undefined}>
            <td className="tick"><input type="checkbox" aria-label={one.title} checked={ticked.has(one.title)} onChange={() => toggle(one.title)} /></td>
            <td><button className="who" data-panel={mediumAddress(one.title, one)}>
              <span><PosterArtwork artwork={posterArtwork(icons, one.poster, one.title, one.kind)} /></span>
              <span>{one.title}<br /><span className="soft">{[followYear(one), one.kind === "movie" ? "Film" : "Série"].filter(Boolean).join(" · ")}</span></span>
            </button></td>
            <td><Chip tone={STATUS_TONE[shownStatus(one)] as ChipTone} label={followStatusLabel(one)} /></td>
            <td className="num">{followFigures(one) ?? "—"}</td>
            <td className="soft">{nextEpisodeDay(one) ?? "—"}</td>
            <td className="soft">{askSentence(one, nextSearchAt) ?? "—"}</td>
            <td className="num far">{one.searches ?? "—"}</td>
            <td className="soft far">{one.addedAt ? dayOf(one.addedAt) : "—"}</td>
          </tr>
        ))}</tbody>
      </table>
    </>
  );
}
