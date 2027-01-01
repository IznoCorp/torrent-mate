// THE LIST ON SCREEN, for its pills: a panel is raised from a tap, outside the page, and has to know what this list may
// be asked and what each answer would keep.
import type { Kind, Job } from "./types";
import type { ExploreView } from "./view";

/** What an exploration page says of its list. */
export type ListPage = {
  view: ExploreView;
  onView: (view: ExploreView) => void;
  /** The kinds it holds; a network airs shows alone. */
  kinds: readonly Kind[];
  /** A person's jobs and the one the page opens on. */
  jobs?: { offered: readonly Job[]; opening: Job };
  /** Whether what is held may be told from what is not. */
  possession: boolean;
  /** Whether a year may be asked. */
  years?: boolean;
  /** Whether the whole catalogue may be. */
  width?: boolean;
  /** Whether it is of titles to come: the soonest first, and no older ones to ask. */
  ahead?: boolean;
  /** Whether it is read whole, and so may be searched, counted and ordered otherwise than it is served. */
  whole: boolean;
  /** What a view would keep of the titles read, where they are all read. */
  count?: (view: ExploreView) => number;
};

let shown: ListPage | null = null;

/**
 * Says which list is on screen.
 *
 * @param page The list.
 * @returns What takes it off, unless another has taken its place.
 */
export function publishList(page: ListPage): () => void {
  shown = page;
  return () => {
    if (shown === page) shown = null;
  };
}

/** The list on screen, or none. */
export const listOnScreen = (): ListPage | null => shown;
