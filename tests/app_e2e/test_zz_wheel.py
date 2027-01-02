"""Temporary diagnosis of the nightly's webkit-up scroll, removed before review."""

import json

import pytest

from tests.app_e2e.test_lists_hold_still import READ, SEEN, _medium
from tests.app_e2e.test_other_engines import browser, context  # noqa: F401

pytestmark = pytest.mark.app_e2e

SPY = """(() => { window.__log = []; const port = () => document.querySelector('#port');
  const say = (w) => window.__log.push([Math.round(performance.now()), w, port() && Math.round(port().scrollTop)]);
  const by = Element.prototype.scrollBy;
  Element.prototype.scrollBy = function (...a) { say('by ' + a[0].top); by.apply(this, a); say('done'); };
  document.addEventListener('scroll', () => say('s'), true);
  document.addEventListener('wheel', () => say('w'), true);
})();"""

AT = """() => Object.fromEntries([...document.querySelectorAll('#port [data-part="card/body"][data-panel]')]
    .map((row) => [row.dataset.panel, row.getBoundingClientRect().top]))"""


@pytest.mark.parametrize(("leaves", "batch"), [(True, 0), (True, 1), (True, 2), (True, 3), (False, 0), (False, 1)])
def test_zz(app_server, signed_in_page, leaves, batch):
    """Record where the rows stand after an upward scroll, early and late."""
    page = signed_in_page
    page.add_init_script(SPY)
    held: list = []
    page.route(
        "**/api/v1/acquisition/followed*",
        lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(held)),
    )
    page.clock.install()
    seen = []
    for trial in range(10):
        held[:] = [_medium(n) for n in range(1, 41)]
        page.goto(f"{app_server.origin}/acquisition")
        page.locator("#port [data-part='card/body']").nth(7).wait_for()
        page.evaluate("document.querySelector('#port').scrollTop = 1800")
        page.wait_for_timeout(400)
        before = page.evaluate(READ)
        if leaves:
            del held[3]
        page.evaluate(SEEN, "hidden")
        page.clock.fast_forward("02:00")
        page.mouse.move(200, 500)
        page.evaluate("window.__log = []")
        for turn in range(12):
            page.mouse.wheel(0, -40)
            if turn == 2:
                page.evaluate(SEEN, "visible")
            page.wait_for_timeout(40)
        page.wait_for_timeout(600)
        early = {round(page.evaluate(AT)[name] - top) for name, top in before.items()}
        page.wait_for_timeout(2000)
        late = {round(page.evaluate(AT)[name] - top) for name, top in before.items()}
        log = page.evaluate("window.__log")
        entry = {"trial": trial, "early": sorted(early), "late": sorted(late)}
        if early != {480} or late != {480} or trial == 0:
            entry["log"] = log
        seen.append(entry)
    print("ZZ", leaves, batch, json.dumps(seen))
    pytest.fail("diagnosis: " + json.dumps(seen))
