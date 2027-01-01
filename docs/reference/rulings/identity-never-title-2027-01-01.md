# A medium is matched by its identifiers, never by its title (2027-01-01)

- **2027-01-01, about 16:05 Paris**, verbatim: « le match des séries/films ne devrait pas se faire sur des titres, mais
  sur des identifiants, et si ce n'est pas possible sur des identifiants alors au minimum sur titre + année + ... des
  critères d'unicité ! C'est un principe qui doit s'appliquer partout dans l'app ! »

How it is read, on the server and on the interface:

1. Two records that name one provider in common are the same medium, or not, by that identifier and the kind alone. A
   film and a show are never one.
2. Sharing no provider, they are the same only where title, year and kind are stated by both, agree, and agree with
   nothing else on either side.
3. Anything else is **not known**, never a yes: a year apart, a year or a kind missing, two that fit. Nothing is said
   held or followed, and no act that deletes, stops, files or sends leaves on it.

Titles are still compared to draw, to sort and to search. The one rule of the interface is
`webui/design/src/lib/same-medium.ts`; `scripts/check-title-match.py` refuses a comparison of titles elsewhere.
