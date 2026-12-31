// ANIME AND ANIMATED SERIES ARE ONE (ruling 2026-12-31): the interface's one place that says so. The engine keeps both
// leaf categories, since folders on disk carry each; a reader is offered one lens, one name, one choice.

/** The two leaf categories of an animated series: the one new shows take, then the one held folders still carry. */
export const ANIMATED_SERIES: readonly [string, string] = ["tv_shows_animation", "anime"];

/**
 * A setting's choices as they are offered: the former category only while it is the value held.
 *
 * @param choices The values the setting takes.
 * @param held The value it holds.
 * @returns The choices, one of the two animated categories alone unless the former one is held.
 */
export function offeredChoices(choices: readonly string[], held: string): readonly string[] {
  const [kept, former] = ANIMATED_SERIES;
  return held === former || !choices.includes(kept) ? choices : choices.filter((choice) => choice !== former);
}
