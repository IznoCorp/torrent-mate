// The fields the media screen and its parts read off a sheet, narrowed.
// The fields this screen reads off a sheet, in the contract's names. A placeholder
// carries only what the tap knew and a movie and a show do not carry the same keys, so every
// field is optional — a narrowed view of `MediaSheet`, never a claim about
// what a sheet always has.
import type { Schemas } from "../../lib/contract-schemas";

export type SheetEpisode = { number: number; title: string | null; airDate?: string | null };
export type CatalogSeason = Schemas["SeasonSummary"];
export type MediaSheetFields = {
  kind?: string;
  year?: string;
  rating?: number | null;
  /** The genres as the provider states them, tokens the interface names (X4). */
  genres?: Schemas["GenreId"][] | null;
  runtime?: number | null;
  overview?: string | null;
  directors?: string[];
  creators?: string[];
  cast?: { name: string; role?: string }[];
  ids?: Record<string, string | number>;
  /** Where the medium stands at its provider, a token the interface names. */
  status?: Schemas["MediaStatus"] | null;
  seasons?: CatalogSeason[];
  episodes?: Record<string, SheetEpisode[]>;
  /**
   * When the metadata was last re-read from the providers, or null.
   *
   * NULL IS THE ORDINARY ANSWER, not an absence to paper over: nothing has been
   * re-read in a session that has just begun, and the « Métadonnées rafraîchies »
   * row says what it always said until a re-scrape moves it (B-383).
   */
  metadataRefreshedAt?: string | null;
  /** Why the provider gave nothing of a medium the library holds: what it alone says is then unread, never none. */
  providerRefusal?: Schemas["MediaSheet"]["providerRefusal"];
  /** Whether its library folder is still being read: what it lacks is not known yet. */
  folderBeingRead?: boolean;
  /** Read ahead of its opening: what the folder lacks has not been asked yet (the interface's own mark). */
  folderAwaited?: boolean;
  /**
   * Whether the reader holds it: true, false, or NULL for « nobody knows ». The
   * contract's own third value — `ownership` is nullable, null when the library
   * database is unavailable — and a type that admitted only two made the third
   * indistinguishable from « not owned ».
   */
  owned?: boolean | null;
};

// The slice of a served follow this screen reads: its title, the provider ids it is
// matched by, its status, which says whether it is paused, and who asked for it and paused it: what its pause reads.
export type Follow = {
  title: string; year?: Schemas["Follow"]["year"]; ids?: Record<string, number | string> | null; status?: string;
  kind?: Schemas["Follow"]["kind"]; requesters?: Schemas["Follow"]["requesters"]; keptGoingBy?: Schemas["Follow"]["keptGoingBy"]; ownPaused?: boolean; paused?: boolean;
  /** A film's release, while it is ahead: its date, or that the provider names none, or that nobody asked it yet. */
  releaseDate?: string; releaseUndated?: boolean; releaseUnread?: boolean;
  /** The film its request brought in its place, nothing seeking this one any more. */
  answeredBy?: string;
};

// One row of the season list: an owned-seasons row (`[n, aired, own]` from
// `seasonsOf`) and a catalogue row (`{ n, ep, air }` from the sheet) are
// folded into the same shape before rendering, exactly as `sheetSeasonsHTML`
// folds them.
export type SeasonRow = {
  n: number;
  aired: number | null;
  own: number;
  air?: string;
};
