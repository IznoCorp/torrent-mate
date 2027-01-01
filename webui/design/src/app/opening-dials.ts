// THE DIALS THE INTERFACE OPENS ON — which page, which tab of Acquisition and of
// Trackers, and how the Médiathèque lists. One table, read by the arrival for the
// opening state (B-548, B-554).

/** The opening value of every navigation dial. */
export const OPENING_DIALS = {
  page: "acq",
  acqTab: "now",
  libLens: "cat",
  libCat: "all",
  libMode: "grid",
  /* « Trackers »: its open tab, the tracker « Torrents » is filtered to, and
     whether its obligation is over. */
  trackersTab: "torrents",
  trackersFilter: "",
  trackersObligation: "",
  /* « Lecture »: its open tab, and what the history is filtered to. */
  playTab: "now",
  playPerson: "",
  playPeriod: "",
  playKind: "",
  playDevice: "",
  /* What the detail beside the list shows, on a desktop: no address holds it. */
  playChosen: "",
  playViewing: 0,
} as const;
