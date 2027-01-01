// What the exploration pages read, as the contract serves it.
import type { Schemas } from "../../lib/contract-schemas";

/** One title of a person's, a studio's or a saga's list. */
export type ExploreTitle = Schemas["ExploreTitle"];
/** A person's head. */
export type Person = Schemas["ExplorePerson"];
/** A studio's or a network's head. */
export type Studio = Schemas["ExploreStudio"];
/** One page of a person's titles. */
export type PersonTitles = Schemas["PersonTitles"];
/** One page of a studio's titles. */
export type StudioTitles = Schemas["StudioTitles"];
/** What some follows would ask for, read at the tap. */
export type FollowEstimate = Schemas["FollowEstimate"];
/** Films or shows. */
export type Kind = ExploreTitle["kind"];
/** A person's job. */
export type Job = Person["defaultJob"];
