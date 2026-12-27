"""B-572, amended by row 601 (D-11) — every build opens REAL, cold; tm-design carries no maquette control.

B-572 once made tm-design's build open on the dense world (a build-time switch on
Vite's `mode`). Row 601 reverses it: the design host has the real server behind
it, so the dense mock world and the controls that reach it are the harness's
alone. This rule proves both builds COLD, with no `__go` at all:

  * the harness's own build (`npm run build`, no mode) opens REAL.
  * a scratch build made the way tm-design's build is (`--mode design-host`)
    opens REAL too, sends no request carrying `scenario=`, asks
    `GET /api/v1/acquisition/followed` once, and carries neither the design-notes
    entry (`#notesBtn`), the world switch (`#scenarioBtn`) nor the welcome hint.

The scratch copy is built and served on its own — never through `serve.py`,
which always runs the plain `npm run build` and would silently measure the
real world twice.
"""
import asyncio
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import PHONE, PROTOTYPE, Journal, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright
from served_copy import SERVED
from server import start_server

# « En cours » COLD, not the page's own default landing tab — `follows` is
# (`lib/addresses.ts`, the `tab` dial's default), and B-572 is about the tab
# named in its own title, not about whichever one happens to open first.
COLD_PATH = "acquisition?tab=now"

ROOT = pathlib.Path(__file__).resolve().parent.parent
# THE DESIGN HOST'S BUILD ASKS v1 FOR WHAT v1 SERVES (`mocks/passthrough.ts`),
# and this rule serves it with no v1 behind. On tm-design the real v1 answers:
# the owner signed in, the version read, and the acquisition queue « En cours »
# draws, since v1 serves `readAcquisitionQueue`. The design-host leg stands that
# v1 in at the browser — the seed's owner, a version, the queue, and a 404 problem
# for every other served operation — so what is measured is the boot tm-design
# really makes. The queue it answers is the real world's the mocks hold, read off
# the harness's own build: a body typed here would be a second copy of the seed.
QUEUE_PATH = "/api/v1/acquisition/to-handle"
SEEDS = ROOT / "design" / "src" / "mocks" / "seeds"
FOLLOWED_PATH = "/api/v1/acquisition/followed"
SCRATCH_HOME = SERVED / "_dense_boot"
SCRATCH = SCRATCH_HOME / "webui" / "design"


def prepare_scratch() -> None:
    """Builds a scratch copy of the design root — a measurement never writes
    into the operator's source, and this build must run beside R73's own
    scratch copy without sharing a directory with it.
    """
    if SCRATCH_HOME.exists():
        shutil.rmtree(SCRATCH_HOME)
    SCRATCH.mkdir(parents=True)
    design = ROOT / "design"
    for name in ("index.html", "vite.config.mjs", "build-identity.mjs",
                 "worker-source.mjs", "app-bundle.mjs", "package.json", "sw.js"):
        shutil.copy(design / name, SCRATCH / name)
    shutil.copytree(design / "src", SCRATCH / "src")
    (SCRATCH / "node_modules").symlink_to(design / "node_modules")
    (SCRATCH / "assets").symlink_to(design / "assets")
    # The classic scripts and the typeface the document names by absolute URL (`vite.config.mjs` links them).
    (SCRATCH / "boot").symlink_to(design / "boot")
    (SCRATCH / "fonts").symlink_to(design / "fonts")
    # What the tree reaches for OUTSIDE itself — `mocks/declared-status.ts`
    # imports the contract from the repository's `contract/`, outside the
    # design root. Found by reading the sources, never by naming one file
    # here: a name typed into this rule is a second copy of R73's own guard,
    # and it would rot the day a second reach is allowed.
    for module in sorted(SCRATCH.glob("src/**/*.ts")) + sorted(SCRATCH.glob("src/**/*.tsx")):
        for match in re.finditer(r'from "((?:\.\./)+[^"]+)"', module.read_text()):
            # THE FILE, without the query a bundler reads on its address (`028_baseline.sql?raw`).
            target = (module.parent / match.group(1).split("?")[0]).resolve()
            root = SCRATCH.resolve()
            if root in target.parents:
                continue
            step = os.path.relpath(target, root)
            landing = SCRATCH / step
            if not landing.exists():
                landing.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(design / step, landing)


def build_design_host() -> pathlib.Path:
    """Builds the scratch copy in the mode tm-design's own build uses.

    Returns:
        The built `dist/` directory, with `wrapped.html` beside it so
        `start_server` can answer a cold "/" the way the harness host does.
    """
    prepare_scratch()
    subprocess.run(["npm", "run", "build", "--", "--mode", "design-host"],
                    cwd=SCRATCH, check=True, capture_output=True, text=True)
    dist = SCRATCH / "dist"
    shutil.copy2(dist / "index.html", dist / "wrapped.html")
    return dist


def v1_owner() -> dict:
    """The seed's owner, as v1 answers an account.

    Returns:
        The account, its role the seed's Admin.
    """
    seed = json.loads((SEEDS / "account.json").read_text(encoding="utf-8"))
    roles = json.loads((SEEDS / "accounts.json").read_text(encoding="utf-8"))["roles"]
    role = next(one for one in roles if one["id"] == seed["role"])
    return {"id": seed["id"], "name": seed["name"], "email": seed["email"], "role": role,
            "signInKind": seed["signInKind"], "forbiddenWrites": []}


async def real_queue(browser) -> dict:
    """The real world's acquisition queue the mocks hold, as v1's answer would carry it.

    Asked of the harness's own build, whose requests the mock layer answers,
    with no scenario.

    Args:
        browser: A launched Playwright browser.

    Returns:
        The `readAcquisitionQueue` body.
    """
    context = await browser.new_context(**PHONE)
    page = await context.new_page()
    await page.goto(PROTOTYPE, wait_until="load")
    body = await page.evaluate(
        "async (path) => (await fetch(path)).json()", QUEUE_PATH)
    await context.close()
    return body


async def stand_in_for_v1(route, queue: dict) -> None:
    """Answers one request the design host's build sends to v1.

    Args:
        route: The intercepted request.
        queue: The body to answer `readAcquisitionQueue` with.
    """
    path = route.request.url.split("?", 1)[0]
    if path.endswith(QUEUE_PATH):
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(queue))
    elif path.endswith("/api/v1/auth/me") or path.endswith("/api/v1/auth/login"):
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(v1_owner()))
    elif path.endswith(FOLLOWED_PATH):
        # An answer, not a 404: a failed read is retried, and the count below would measure the retry.
        await route.fulfill(status=200, content_type="application/json", body="[]")
    elif path.endswith("/api/v1/version"):
        await route.fulfill(status=200, content_type="application/json",
                            body=json.dumps({"version": "dense-boot", "commit": "dense-boot"}))
    else:
        await route.fulfill(status=404, content_type="application/json", body=json.dumps(
            {"status": 404, "title": "not stood in", "detail": f"{path} is not answered by this rule's v1"}))


async def boot_cold(browser, base_url: str, queue: dict | None = None) -> dict:
    """Opens `<base_url>acquisition?tab=now` fresh, with no `__go` anywhere in it.

    Args:
        browser: A launched Playwright browser.
        base_url: The host's root address, trailing slash included.
        queue: When given, v1 is stood in for, as the design host's build
            needs, and answers this acquisition queue.

    Returns:
        What the cold load drew, and the JS errors it raised.
    """
    context = await browser.new_context(**PHONE)
    if queue is not None:
        await context.route("**/api/v1/**", lambda route: stand_in_for_v1(route, queue))
    page = await context.new_page()
    errors: list[str] = []
    asked: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: asked.append(r.url) if "/api/v1/" in r.url else None)
    await page.goto(base_url + COLD_PATH, wait_until="load")
    await page.evaluate("()=>window.__loadingDone?.()")
    # Past the welcome hint's own delay (900 ms), so its absence is a fact and not an early read.
    await page.wait_for_timeout(1300)
    reading = await page.evaluate("""()=>{
      const v = document.querySelector('#view');
      return {
        scen: window.__store.read().state.scen,
        page: window.__store.read().state.page,
        tab: window.__store.read().state.acqTab,
        cards: v ? v.querySelectorAll('[data-part="card"],[data-part="tile"]').length : 0,
        empty: !!(v && v.querySelector('[data-part="empty-state"]')),
        text: v ? v.textContent.replace(/[ \\n\\t]+/g, ' ').trim().length : 0,
        controls: document.querySelectorAll('#notesBtn,#scenarioBtn').length,
        toast: !!window.__toast?.read()?.shown,
      };
    }""")
    await context.close()
    return {**reading, "errors": errors,
            "scenario_requests": [u for u in asked if "scenario=" in u],
            "followed_requests": [u for u in asked if FOLLOWED_PATH in u]}


async def main() -> None:
    journal = Journal("B-572 / row 601 — every build opens real, cold; tm-design carries no maquette control")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel=browser_channel(), args=chrome_launch_args())
        try:
            # THE REAL WORLD, COLD — the harness's own build, unmodified: the
            # rule that keeps `run.sh`'s copy and the unit suite untouched by
            # this switch.
            real = await boot_cold(browser, PROTOTYPE)
            journal.check(
                "a cold real-world boot lands on Acquisition › En cours, "
                "scen still real, no JS error",
                real["page"] == "acq" and real["tab"] == "now"
                and real["scen"] == "real" and not real["errors"],
                f"{real}")
            journal.check(
                "the real world's own cold state: « En cours » empty, "
                "as `movingReel`'s own seed is",
                real["cards"] == 0 and real["empty"] and real["text"] > 0,
                f"{real}")

            journal.check(
                "the harness's own build still carries the two maquette controls",
                real["controls"] == 2, f"{real}")

            # THE DESIGN HOST, COLD — a scratch build made the way tm-design's
            # own build is, never through `serve.py`.
            queue = await real_queue(browser)
            dist = build_design_host()
            with start_server(dist) as port:
                host = await boot_cold(browser, f"http://127.0.0.1:{port}/", queue)
                journal.check(
                    "a cold tm-design boot (`--mode design-host`) opens real, "
                    "with no __go, no JS error",
                    host["scen"] == "real" and not host["errors"], f"{host}")
                journal.check(
                    "« En cours » is the real world's on the cold design-host boot",
                    host["cards"] == 0 and host["empty"], f"{host}")
                journal.check(
                    "no request of the cold design-host boot carries `scenario=`, "
                    "and the follows are asked once",
                    not host["scenario_requests"] and len(host["followed_requests"]) == 1,
                    f"{host}")
                journal.check(
                    "the design-host build carries no maquette control: "
                    "no design-notes entry, no world switch, no welcome hint",
                    host["controls"] == 0 and not host["toast"], f"{host}")
        finally:
            await browser.close()
            shutil.rmtree(SCRATCH_HOME, ignore_errors=True)
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
