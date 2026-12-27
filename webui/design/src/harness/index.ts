// THE HARNESS MODULE — the named states, their driver, the notes toggle and the
// seams the rules read.
//
// The boot installs it behind `__MOCKS_BUILT_IN__`, so a build without the mock
// layer drops this whole directory: nothing here runs at module evaluation, and
// every table is built by a call. It dies at switchover with `harness.css`.
import { installDriver, type NamedState } from "./drive";
import { installHarnessPanel } from "./panel";
import { publishSeams } from "./publish";
import { accountStates } from "./states/account";
import { acquisitionStates } from "./states/acquisition";
import { seasonRecoveryStates } from "./states/season-recovery";
import { entryStates } from "./states/entry";
import { drawerStates, menuStates, navigationStates, notFoundStates } from "./states/frame";
import { libraryStates } from "./states/library";
import { maintenanceStates } from "./states/maintenance";
import { mediaStates } from "./states/media";
import { relayStates } from "./states/relay";
import { rightsStates } from "./states/rights";
import { signInStates } from "./states/sign-in";
import { creationStates } from "./states/creation";
import { settingsStates } from "./states/settings";
import { systemStates } from "./states/system";
import { trackersStates } from "./states/trackers";
import { crossSeedStates } from "./states/cross-seed";
import { tunnelStates } from "./states/tunnel";
import { blockedStates } from "./states/blocked";
import { seedOnlyStates } from "./states/seed-only";
import { outageStates } from "./states/outage";
import { searchedNothingStates } from "./states/searched-nothing";
import { filingStates } from "./states/filing";
import { replacementWithheldStates } from "./states/replacement-withheld";
import { searchFilteredStates } from "./states/search-filtered";
import { secondReadingStates } from "./states/second-reading";
import { sourceRefusedStates } from "./states/source-refused";
import { stepErrorStates } from "./states/step-error";
import { triggerWaitStates } from "./states/trigger-wait";
import { devLotsStates } from "./states/dev-lots";
import { followAsksStates } from "./states/follow-asks";
import { searchRefusalsStates } from "./states/search-refusals";
import { oneFigureStates } from "./states/one-figure";

/**
 * Every named state, in the order `__states()` has always listed them.
 *
 * The order is kept because a leak from one state into the next is read in
 * that order, and a measurement that moved would be a finding about the order
 * rather than about the interface.
 *
 * Returns:
 *     The table.
 */
function namedStates(): NamedState[] {
  return [
    ...entryStates(),
    ...acquisitionStates(),
    ...seasonRecoveryStates(),
    ...libraryStates(),
    ...tunnelStates(),
    ...blockedStates(),
    ...seedOnlyStates(),
    ...outageStates(),
    ...searchedNothingStates(),
    ...replacementWithheldStates(),
    ...filingStates(),
    ...searchFilteredStates(),
    ...secondReadingStates(),
    ...sourceRefusedStates(),
    ...stepErrorStates(),
    ...triggerWaitStates(),
    ...mediaStates(),
    ...drawerStates(),
    ...menuStates(),
    ...systemStates(),
    ...notFoundStates(),
    ...navigationStates(),
    ...accountStates(),
    ...trackersStates(),
    ...crossSeedStates(),
    ...maintenanceStates(),
    ...settingsStates(),
    ...relayStates(),
    ...rightsStates(),
    ...signInStates(),
    ...creationStates(),
    ...devLotsStates(),
    ...followAsksStates(),
    ...searchRefusalsStates(),
    ...oneFigureStates(),
  ];
}

/** Publishes the seams, then installs the driver, the harness bar's controls and the welcome hint. */
export function installHarness(): void {
  publishSeams();
  // EVERY STATE STARTS FROM A GOOD CONNECTION, and that is not a courtesy to
  // the three relay states — it is what keeps them from leaking into all the
  // others. A forced condition is a global, `__go` drives one state after
  // another in one document, and a state that had drawn a warning would leave
  // every later one drawing it too. Wrapping here rather than asking each state
  // to clean up is the same decision `__reset()` embodies: a state pins what it
  // means to show, and everything else starts from a known place.
  installDriver(
    namedStates().map(([id, label, run]): NamedState => [
      id,
      label,
      () => {
        window.__relay?.reset();
        run();
      },
    ]),
  );
  installHarnessPanel();
}
