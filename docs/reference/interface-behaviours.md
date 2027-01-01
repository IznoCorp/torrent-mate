# Interface behaviours: one behaviour, one part, on every page

BINDING for every change of `webui/design/`. Ordered by the operator on 2027-01-01, after two new pages drawn with
behaviours of their own: « faut que les agents soient en obligation de respecter le design et la charte de
l'application […] on a interdiction de réinventer des nouveaux comportements en doublon ». Enforced by
`webui/design/src/features/one-behaviour.test.ts`.

## Before drawing anything

1. Find the page that already does it. A list of media is « Médiathèque » or « Suivis »; a sheet is the media sheet; a
   choice is the bottom panel.
2. Take its parts. A part needed by two features moves to `ui/` (features never import each other); it is never copied.
3. Nothing fits: that is a question of drawing, asked of the operator with a drawing. Never a new behaviour in a diff.
4. The pull request names the page it took its behaviour from, with captures of both at 390 and 1440.

## What every list does

| Need | Behaviour | Part |
| --- | --- | --- |
| Show films and shows | Together, by default; the kind is a filter, never tabs | the filter panel |
| Filter | ONE pill carrying the choice and its count; it opens the bottom panel | `ui/pill-select.tsx`, `choicesDescriptor`, `choiceGroupsDescriptor` for several questions |
| Sort | ONE pill beside it, same panel | `ui/pill-select.tsx` |
| Search inside the list | The zone's field | `ui/list-zone.tsx` |
| List or gallery | The zone's switch | `ui/list-zone.tsx` |
| A gallery | Three posters a line at 390 | `posterGrid`, `ui/tile.ts` |
| Say a medium is held | One small tick in the poster's corner, white on a dark scrim, with its words for a screen reader; no control, no « + » on a poster; a show held in part has the same tick, its count is in the panel | `ui/tile.ts` (`held`, `heldTickMarkup`) |
| A card | Low, the same height for all, NO button on it | `ui/card-markup.ts` |

- The list starts as high as possible: nothing stands above it but its zone. No block of explanation, no schedule line.
- Every figure of a page equals the titles its list holds under that filter: a section set aside is never in the
  list's figures.
- A section set aside (what is to come, small parts) is a row that opens its own list: the same page at its own address,
  with its own count. « À venir » stands over the main list, the others at its foot; a row that would open nothing is
  not drawn. Nothing folds open inside a list.
- « Retour » gives the list back as it was: the filter, the sort and the place are kept.
- A LIST STAYS STILL. Nothing moves what the reader looks at: not an answer of the server, not a next page, not a row that
  leaves or comes above. `lib/hold-still.ts` does it for every scrolling view, lists and sheets, whatever draws them: a
  list holds no place of its own, and the browser's anchoring is off in `styles/base.css`. A row that is the same is the same element: React draws with keys, and markup goes
  through `lib/keyed-rows.ts`. Held by `tests/app_e2e/test_lists_hold_still.py`.

## What every medium does

| Gesture | What happens |
| --- | --- |
| Tap on a poster | Its sheet |
| Tap on the rest of a card | Its bottom panel |
| Long press or right click on any poster, anywhere | The same bottom panel, with the acts that fit its state |

- A press is said by a slight shrink. A card, a row or a poster is never see-through, held, tapped or moved.
- Every act stands in the bottom panel or on the sheet. None on a card, a row or a poster.
- The panel leads with the act that answers the state; what takes away comes last.
- Only a medium is followed: never a person, a studio or a saga.
- A show held and no longer followed is offered « Relancer le suivi », never « Suivre ».

## What every sentence and colour does

- Everyday words. A line somebody of the household does not understand is a defect of the interface.
- Red is for what is broken. What waits for an answer is neutral, and says what is waited for.
- Advanced information (how a medium was identified, what a tracker counted) is for the right `library.details`.
- What an account has no right to is not drawn, rather than drawn as refused.
- At 390, nothing used often stands at the top centre of the screen, where phones have their camera.
