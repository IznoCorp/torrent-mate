// THE DESKTOP STUDY'S SWITCH — this branch only, never merged.
//
// One build draws the interface as it is and each direction of the study: the direction and the
// fill are read from the device's storage before anything is drawn, so a capture sets them first.

/** A direction of the study: none is the interface as it is. */
export type StudyDirection = "" | "cards" | "split" | "table";

/** How much the mock library holds: the seeds, a real household's fill, or the near-empty state. */
export type StudyFill = "" | "full" | "near";

/** What the device's storage says, empty where there is no browser. */
function kept(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

/** The direction drawn. */
export const studyDirection = (): StudyDirection => kept("tm-study") as StudyDirection;

/** The medium sheet's direction: « banner » or « poster ». */
export const studySheet = (): string => kept("tm-study-sheet");

/** The fill drawn. */
export const studyFill = (): StudyFill => kept("tm-study-fill") as StudyFill;

/** Whether the window is a desktop's, where the study draws. */
export const studyWide = (): boolean => studyDirection() !== "" && matchMedia("(min-width: 64rem)").matches;

if (typeof document !== "undefined") {
  if (studyDirection() !== "") document.documentElement.dataset.study = studyDirection();
  if (studySheet() !== "") document.documentElement.dataset.studySheet = studySheet();
}

// The row whose detail is beside the list, marked at the press.
if (typeof document !== "undefined" && studyDirection() === "split") {
  document.addEventListener("click", (event) => {
    const card = (event.target as Element | null)?.closest?.("#view .card");
    if (!card) return;
    document.querySelectorAll("[data-study-chosen]").forEach((one) => one.removeAttribute("data-study-chosen"));
    card.setAttribute("data-study-chosen", "");
  }, true);
}
