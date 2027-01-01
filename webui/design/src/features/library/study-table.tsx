// THE STUDY'S TABLE of the library — direction C, this branch only.
import type { ReactElement } from "react";
import { PosterArtwork } from "../../ui/poster";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { identityAttributes } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import type { LibraryRow } from "./types";

/** The titles held, as a table. */
export function StudyLibraryTable({ rows, categories }: { rows: (LibraryRow & { k?: string; category?: string })[]; categories: Readonly<Record<string, string>> }): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <table className="study-table">
      <thead><tr><th className="tick"></th>{["Titre", "Année", "Genre", "Synopsis"].map((one) => (
        <th key={one} ><button>{one}</button></th>))}</tr></thead>
      <tbody>{rows.map((one) => (
        <tr key={one.title + JSON.stringify(one.ids)}>
          <td className="tick"><input type="checkbox" aria-label={one.title} /></td>
          <td style={{ minWidth: 260 }}><button className="who" data-mediasheet={one.title} {...identityAttributes(one.ids, one.kind)} data-panel={mediumAddress(one.title, one)}>
            <span><PosterArtwork artwork={posterArtwork(icons, one.poster, one.title, one.k)} /></span><span>{one.title}</span>
          </button></td>
          <td className="soft">{one.year ?? "—"}</td>
          <td className="soft" style={{ whiteSpace: "nowrap" }}>{(one.category && categories[one.category]) ?? (one.kind === "movie" ? "Film" : "Série")}</td>
          <td className="soft"><span style={{ display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>{one.overview ?? "—"}</span></td>
        </tr>
      ))}</tbody>
    </table>
  );
}
