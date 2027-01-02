// What Acquisitions contributes to the bottom panel, in one import.
//
// `app/panel-contributions.ts` names ONE line per feature and never one per
// producer, so this feature gathers its own siblings here. Each import runs a
// module for its SIDE EFFECT: it registers what produces a descriptor.
import "./panel-journey";
// And the list of a show's journeys, one line a season.
import "./panel-journeys";
// The field of a film's year, which the journey sheet draws where no source dates the film.
import "./panel-film-year";
import "./panel-more";
import "./panel-suggestion";
import "./panel-discover-header";
import "./panel-add";
import "./panel-follow";
// And those of the cards of « À traiter » that are no medium.
import "./panel-long-wait";
import "./panel-no-medium";
// And the settled decision's block, which the journey sheet and the media screen
// draw: it registers the « decision » kind, so it is named here like every other
// block module rather than reached through whichever file imports its helpers.
import "./decision-block";
