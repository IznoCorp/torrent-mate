// The identifiers of a medium and the actions a sheet offers: rescrape and
// delete for what is owned, follow or add for what is not.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useTranslation } from "react-i18next";
import { Chip } from "../../ui/chip";
import { useDesk } from "../../lib/desk";
import { sheetActsPlace, sheetHeadingPlace } from "./variants";
import { NoInfo } from "./no-info";
import { Icon } from "../../ui/icon";
import { SkeletonLine } from "../../ui/state-surfaces";
import { actionButton, actionDetail, factKey, factsPanel, keyValueRow, mentionedAction, sectionHeading, sheetActions } from "../../ui/variants";
import { followedByOthers, followedWith, ownPauseWords, type Shared } from "../../lib/co-followers";
import { dateLabel } from "./format";
import { readsTheMocksSample } from "../../lib/mock-sample";
import { useRights } from "../../lib/account";
import { isAddKept, isAddOut } from "../../lib/adds-out";
import { STANDING_CHIP, type FollowStanding } from "./follow-of";
import type { Action } from "../../ui/panel/contract";
import { mediaRefOf, refKey } from "../../lib/membership";

// The rights under which an account asks for media or sees what others asked: without one it has no follow to be told of.
const FOLLOW_READERS = ["acquisition.request", "acquisition.follow", "acquisition.see.others"] as const;

/**
 * The attributes a panel's act carries on a button of the sheet: its verb first, then what it names.
 *
 * @param act The act.
 * @returns Them.
 */
function attributesOf(act: Action): Record<`data-${string}`, string> {
  return Object.fromEntries(Object.entries(act.target ?? {}).map(([name, value]) => [`data-${name}`, String(value)]));
}

export function MediaDetails({
  title,
  isFilm,
  owns,
  followed,
  standing,
  follow,
  pauses = [],
  prov,
  inFlight,
  identified,
  metadataRefreshedAt,
  acquiring = false,
  replacing = null,
  acquisitionMoves = true,
  acquisitionLeft = false,
  acquisitionPanel = null,
  journeys = null,
  followUnread = false,
  nothingToFollow = false,
  requestUnread = false,
  answeredBy,
}: {
  title: string;
  /** True for a film, false for a series, null while the kind is in flight. */
  isFilm: boolean | null;
  owns: boolean;
  followed: boolean;
  /** Where the follow stands — a paused follow reads « en pause », as in Suivis. */
  standing: FollowStanding;
  /** The medium's follow, whoever holds it. */
  follow?: Shared & { title?: string; ownPaused?: boolean; paused?: boolean };
  /** The pauses the account is offered on the show's follow. */
  pauses?: Action[];
  prov: Record<string, string | number>;
  /** Whether the sheet's read is still out — identifiers not yet known are a skeleton row, never an absence. */
  inFlight: boolean;
  /** Whether a medium was identified at all. With none, ownership is unknown, not false. */
  identified: boolean;
  /**
   * When the metadata was last re-read from the providers, or null when it has
   * not been. The « Métadonnées rafraîchies » row draws it; null keeps the
   * constant the row showed before this field existed.
   */
  metadataRefreshedAt: string | null;
  /** Whether an acquisition of this film is live: « Ajouter » is then a second ask over a running download. */
  acquiring?: boolean;
  /** Whether that acquisition's download is complete and will never be filed as it stands: the act says so. */
  acquisitionLeft?: boolean;
  /** Whether something of the request really moves: the way to its card says « en cours » only then. */
  acquisitionMoves?: boolean;
  /** The panel address of that live card, or null when the card serves no id to address it by. */
  acquisitionPanel?: string | null;
  /** The replacement the account already asks of the film held: its card, and whether it moves. Null where it asks none. */
  replacing?: { panel: string | null; moves: boolean } | null;
  /** What leads to the show's journeys under way, null where none is. */
  journeys?: Action | null;
  /** Whether the follows could not be read: « inactif » and « Suivre » would answer for them. */
  followUnread?: boolean;
  /** Whether the show is over and held whole: its follow is refused, so it is not offered. */
  nothingToFollow?: boolean;
  /** Whether what is being acquired could not be read: a film is not asked for again over an acquisition nobody saw. */
  requestUnread?: boolean;
  /** The film its request brought in its place, corrected since: the act then searches this one again. */
  answeredBy?: string;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  const desk = useDesk();
  // THE LIBRARY'S WRITES AND THE REQUEST ARE RIGHTS (§ 17): absent, never
  // greyed, for an account that does not hold them — the library is whole to
  // read, so nothing missing needs explaining (§ 3.0).
  const rights = useRights();
  const theirs = followedByOthers(follow, rights);
  const together = followedWith(follow, rights);
  const paused = follow === undefined ? null : ownPauseWords(follow, rights);
  const rescrape = rights.holds("library.rescrape");
  const remove = rights.holds("library.delete");
  // THE REMOVAL IS HANDED THE SHEET'S OWN IDENTITY — the one its address names,
  // TMDB first for a film — never the title, which two media may share.
  const removalRef = mediaRefOf(prov, isFilm ? "movie" : "show");
  const request = rights.holds("acquisition.request");
  // THE REPLACEMENT'S RIGHT IS THE DELETION'S, since the filing replaces the copy the library holds; or the choice of
  // one's own quality, for a copy above the one in place (operator, 2026-12-31). THE ACT IS
  // OFFERED ON EVERY RIGHT IT ASKS: it first reads the film by its id from the provider search (the copy in
  // place as the server reads it now), which asks `acquisition.request` — offered without it, the tap was
  // answered 403 and the reader was told the copy could not be read.
  const tmdb = Number(prov.tmdb);
  // ITS QUALITY PROFILE, CHOSEN BEFORE IT IS ASKED FOR, beside the act that asks: the page it opens carries both.
  const profileDoor = !request || !rights.holds("acquisition.quality.own") || removalRef === null ? null : (
    <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" data-profile={title}
      data-follow-key={refKey(removalRef)} data-kind={isFilm ? "movie" : "show"}>
      <Icon paths={icons.sort} />
      {t("panels.add.chooseProfile")}
    </button>
  );
  const medium = { title, kind: isFilm === null ? null : isFilm ? "movie" : "show", ids: prov };
  const addOut = isAddOut(medium);
  // ASKED, NOT ANSWERED: the follows held list the add from the tap, and « ✓ » is the server's word. ONE THE DEVICE
  // KEEPS waits too, whether this page made it or the one before it: « Follow » is not offered a second time.
  const kept = isAddKept(medium);
  const asked = addOut || kept ? (
    <button className={actionButton({ kind: "add", tone: "done" })} data-part="media/add" disabled>
      {t(`screens.add.verb.${addOut ? (isFilm ? "adding" : "following") : isFilm ? "addKept" : "followKept"}`)}
    </button>
  ) : null;
  // THE PAUSE OF ITS FOLLOW, Suivis's own act: a followed show's sheet offered the deletion of its files and no way to
  // set the follow aside. Not over a follow the server has not answered yet, which holds nothing to pause.
  const pauseButtons = isFilm !== false || asked !== null ? [] : pauses.map((act) => (
    // KEYED BY ITS VERB, never by its words: they change at the tap, and the button drawn anew was no longer held.
    <button key={Object.keys(act.target ?? {})[0]} className={actionButton({ kind: "panelAction" })} data-part="sheet/action" {...attributesOf(act)}>
      <Icon paths={act.icone ?? icons.pause} />
      {act.detail === undefined ? act.text : (
        <span className={mentionedAction()}>{act.text}<span className={actionDetail()}>{act.detail}</span></span>
      )}
    </button>
  ));
  // OTHERS FOLLOW IT, and the account may too (operator, 2026-12-30): said whatever else the sheet offers, since the
  // seasons on their way are theirs. NOT FOR A FILM THE LIBRARY HOLDS, which is replaced and never followed again.
  const joins = theirs !== null && asked === null && request && identified && isFilm !== null
    && !(isFilm && owns) && Object.keys(prov).length > 0;
  const join = theirs === null ? null : (<>
    <NoInfo>{t("panels.follow.followedBy", { names: theirs })}</NoInfo>
    {joins ? (
      <button className={actionButton({ kind: "panelAction", tone: "primary" })} data-part="sheet/action"
        // THE FOLLOW'S OWN TITLE: a filed show is titled after its folder, year and all.
        data-follow={follow?.title ?? title} data-fkind={isFilm ? "movie" : "show"} data-follow-ids={JSON.stringify(prov)}>
        <Icon paths={icons.plus} />
        {t("panels.follow.followToo")}
      </button>
    ) : null}
  </>);
  const replaceId = isFilm === true && !requestUnread && (remove || rights.holds("acquisition.quality.own")) && request && Number.isInteger(tmdb) && tmdb > 0 ? String(tmdb) : null;
  // THE PROVIDERS' NUMBERS AND WHEN THE METADATA WERE READ are advanced information; with no follow to tell of either,
  // the section has no line and is not drawn.
  const isDetailed = rights.holds("library.details");
  const followTold = rights.holdsAny(FOLLOW_READERS);
  const information = !isDetailed && !followTold ? null : (
      <div key="information">
        <h2 className={`${sectionHeading()} ${sheetHeadingPlace()}`} data-part="heading">
          {t("screens.media.information")}
        </h2>
        <div className={factsPanel()} data-part="panel">
          {/* AN ACCOUNT WITH NO FOLLOW TO SEE IS TOLD NONE: « inactif » of a followed medium is a verdict
              nobody gave it. */}
          {!followTold ? null : (
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.follow")}</span>
              {/* THE SCREEN'S OWN READING, passed down (`followedAs`, B-676): this row
                  had a stricter test of its own (the exact title, or the title cut at
                  « ( »), so a follow recorded under its year read « actif » in the
                  header and « inactif » here. The APP'S ONE ON/OFF PAIR, « actif /
                  inactif », in its chip — and « en pause » for a paused follow (D12). */}
              <span>
                {/* NOT FOLLOWED YET, NOR « inactif »: the ask waits on this device. */}
                {followUnread ? t("screens.media.unread") : kept && !addOut ? <Chip tone="neutral" label={t("states.waiting")} />
                  : <Chip tone={STANDING_CHIP[standing].tone} label={t(STANDING_CHIP[standing].word)} />}
              </span>
            </div>
          )}
          {isDetailed && inFlight && Object.keys(prov).length === 0 ? (
            <div className={keyValueRow()} data-part="key-value">
              <span><SkeletonLine width="short" /></span>
              <span><SkeletonLine width="half" /></span>
            </div>
          ) : null}
          {(isDetailed ? Object.entries(prov) : []).map(([key, value]) => (
            <div className={keyValueRow()} data-part="key-value" key={key}>
              <span>{key.toUpperCase()}</span>
              <span className={factKey()}>
                {String(value)}
              </span>
            </div>
          ))}
          {/* THIS DATE WAS A CONSTANT, printed as a fact in every state — in
              flight, at rest, over a sheet that answered with nothing and over
              one that failed. The demand it named is SERVED since B-383: the
              contract carries `metadataRefreshedAt`, the re-scrape verb moves
              it, and this row reads it. The constant stays as the NULL case and
              only as that — nothing has been re-read in a session that has just
              begun, and the row then says what it has always said. Named because
              this screen's whole subject is what a surface may claim about data
              it has not got. */}
          {/* The constant is the mocks' sample's: a server that holds no date gets no row. */}
          {isDetailed && (metadataRefreshedAt || readsTheMocksSample()) ? (
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.metadataRefreshed")}</span>
              <span data-part="media/refreshed">
                {metadataRefreshedAt
                  ? dateLabel(metadataRefreshedAt) ?? metadataRefreshedAt
                  : t("screens.media.metadataRefreshedValue")}
              </span>
            </div>
          ) : null}
        </div>
      </div>

  );
  const acts = (
      <div key="acts" className={`${sheetActions({ secondary: true })} ${sheetActsPlace()}`} data-part="sheet/actions">
        {join}
        {together === null ? null : <NoInfo>{paused ?? t("panels.follow.followedWith", { names: together })}</NoInfo>}
        {!identified ? (
          // NOTHING IS OFFERED FOR A MEDIUM NOBODY HAS IDENTIFIED. Not the
          // destructive pair, which would act on an ownership nobody knows, and
          // not the follow, which would ask the machine to watch a title no
          // read has confirmed.
          inFlight ? <SkeletonLine width="half" /> : null
        ) : owns ? (
          <>
            {pauseButtons}
            {asked}
            {/* A SHOW HELD AND FOLLOWED BY NOBODY IS OFFERED ITS FOLLOW: it is what searches for the episodes that
                miss and the ones to come, and the sheet offered it only for a show the library does not hold. */}
            {isFilm === false && !nothingToFollow && !followed && !followUnread && asked === null && request && Object.keys(prov).length > 0 ? (
            <><button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" data-follow={title}
              data-follow-ids={JSON.stringify(prov)}>
              <Icon paths={icons.refresh} />
              {/* HELD ALREADY: « Suivre » left one wondering what it would do of a show that is there. */}
              {t("screens.media.relaunchVerb")}
            </button>{" "}{profileDoor}</>
            ) : null}{" "}
            {/* IT SAID A SENTENCE AND SENT NOTHING (B-383). `data-toast` draws a
                message and does nothing else, so the operator was told the
                metadata would be re-fetched over a world in which nothing had
                been asked. `data-rescrape` is the verb both surfaces share —
                this one and the follow panel's — and it calls the operation. */}
            {rescrape ? (
            <button
              className={actionButton({ kind: "panelAction" })}
              data-part="sheet/action"
              data-rescrape={title}
              // BY THE IDENTITY THE SHEET'S OWN ADDRESS NAMES (rows 736, 643), as the follow panel's act carries
              // it: two media of one title are never told apart by which the cache answers first.
              {...(removalRef === null ? {} : {
                "data-provider": removalRef.provider,
                "data-provider-id": removalRef.providerId,
                "data-kind": isFilm ? "movie" : "show",
              })}
            >
              <Icon paths={icons.refresh} />
              {t("screens.media.rescrape")}
            </button>
            ) : null}{" "}
            {/* A FILM IN PLACE IS REPLACED, never added again: the act asks first, saying the folder and
                the quality that go and that the copy stays until the new one is filed (DOIT-8,
                `replace-film.ts`). By the film's TMDB id, which is what the request sends. While a
                replacement the account asks runs, the act is the way to its card. */}
            {replaceId === null && !acquiring ? null : replacing !== null ? (
              replacing.panel === null ? null : (
                <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" data-panel={replacing.panel}>
                  <Icon paths={icons.right} />
                  {t(replacing.moves ? "screens.media.seeAcquisition" : "screens.media.seeRequest")}
                </button>
              )
            ) : acquiring ? (
              acquisitionPanel !== null ? (
                <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" data-panel={acquisitionPanel}>
                  <Icon paths={icons.right} />
                  {t("screens.media.seeAcquisition")}
                </button>
              ) : null
            ) : (
              <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" data-replacefilm={replaceId}>
                <Icon paths={icons.refresh} />
                {t("screens.media.replace")}
              </button>
            )}{" "}
            {remove && removalRef !== null ? (
            <button className={actionButton({ kind: "panelAction", tone: "danger" })} data-part="sheet/action" data-tone="danger" data-del={title} data-del-ref={refKey(removalRef)} data-del-kind={isFilm ? "movie" : "show"}>
              <Icon paths={icons.trash} />
              {t("screens.media.delete")}
            </button>
            ) : null}
          </>
        ) : isFilm === null ? (
          // THE FOLLOW'S VERB IS THE KIND: one word for a series, another for a
          // film. With the kind still unknown there is no verb to write, and
          // this branch printed the unknown-word as its label while the
          // attribute behind it sent the series value to the act. A button that
          // follows as a series what may be a film is worse than a button
          // nobody drew. The destructive pair above is untouched: deleting from
          // the library asks the kind nothing.
          //
          // AND AT REST IT SAYS SO. Drawing nothing at all leaves a block that
          // offered an action silently empty, which reads as a surface that
          // forgot rather than one that is waiting.
          inFlight ? (
            <SkeletonLine width="half" />
          ) : (
            <NoInfo>{t("screens.media.followWaitsForKind")}</NoInfo>
          )
        ) : acquiring ? (
          // THE ACQUISITION IS RUNNING: the act is to go and see it, never to ask again. The
          // address is the card's own (`cardPanelAddress`), opened by the delegation every card
          // uses; a card serving no id yet has no address, and no act is drawn.
          acquisitionPanel !== null ? (
            <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" data-panel={acquisitionPanel}>
              <Icon paths={icons.right} />
              {t(acquisitionLeft ? "screens.media.seeAcquisitionNotFiled" : acquisitionMoves ? "screens.media.seeAcquisition" : "screens.media.seeRequest")}
            </button>
          ) : null
        ) : asked !== null ? asked : followUnread || (isFilm && requestUnread) ? (
          // ASKED FOR ALREADY, OR NOT: nobody read it, and the surface above reads it again.
          request ? <NoInfo>{t("screens.media.askWaitsForRead")}</NoInfo> : null
        ) : theirs !== null && answeredBy === undefined ? null : followed && answeredBy === undefined ? (
          <button className={actionButton({ kind: "add", tone: "done" })} data-part="media/add" disabled>
            <Icon paths={icons.check} />
            {isFilm ? t("screens.media.added") : t("screens.media.followed")}
          </button>
        ) : !request ? null : (<>
          {/* No sheet-refresh attribute: this screen re-renders from the store, which the follow act bumps, and the
              button becomes `mediaadd done` in place.
          */}
          <button
            className={actionButton({ kind: "add" })}
            data-part="media/add"
            data-follow={title}
            // french-ok: a data-* VALUE, frozen with the DOM contract
            data-fkind={isFilm ? "Film" : "Série"}
            // THE IDENTITY TRAVELS WITH THE ACT, beside the kind and spelled
            // the same way. The layer refuses a create it can identify from
            // nothing (B-366) and otherwise joins the title against what it
            // serves — a fallback, not an identity: a medium whose title no
            // list carries would have been refused, and this sheet is the one
            // surface that reaches such a medium. The identifiers are the
            // sheet's own read, which is what the rows above print.
            data-follow-ids={
              Object.keys(prov).length > 0 ? JSON.stringify(prov) : undefined
            }
          >
            <Icon paths={icons.plus} />
            {answeredBy !== undefined ? t("screens.media.askAgain") : isFilm ? t("screens.media.add") : t("screens.media.followVerb")}
          </button>{" "}
          {profileDoor}
        </>)}
        {identified && !owns ? pauseButtons : null}
        {/* WHAT RUNS FOR THIS SHOW, held or not, followed or not: its journey, or the list of them, one a season.
            LAST: it comes and goes with a season's asking, and above the others it pushed them from under the finger. */}
        {journeys === null ? null : (
          <button className={actionButton({ kind: "panelAction" })} data-part="sheet/action" {...attributesOf(journeys)}>
            <Icon paths={journeys.icone ?? icons.list} />
            {journeys.text}
          </button>
        )}
      </div>
  );
  // THE DOCUMENT FOLLOWS WHAT IS SEEN (Tab, a screen reader): a desktop's second column draws the acts first.
  return <>{desk ? [acts, information] : [information, acts]}</>;
}
