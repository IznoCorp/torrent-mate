"""The interface v1's own web process serves: public sign-in files, everything else behind a live session.

The served folder holds the real sign-in pages and a stand-in application
(``tests/_served_interface``); the process is the standalone builder's, with its own session store.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from personalscraper.app import composition
from personalscraper.app.accounts.credentials import OwnerPlexIdentity
from personalscraper.app.build_info import BuildInfo
from personalscraper.app.composition import build_app_services
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.interface import _WORDED, PUBLIC_FILES
from personalscraper.http_v1.served_identity import identity_element
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests._served_interface import BUNDLE, DOCUMENT, gate_pages, stand_in_build

_WEBUI = Path(__file__).resolve().parents[2] / "webui"
_PER_LANGUAGE = ("/manifest.webmanifest", "/offline.html")
_FRENCH = {"Accept-Language": "fr-FR,fr;q=0.9"}
#: The document as the suite's environment, production, serves it: under production's name.
_DOCUMENT = DOCUMENT.replace(b"TorrentMate Design", b"TorrentMate")


def _settings() -> Settings:
    """Settings that never read the real ``.env``.

    Returns:
        The settings.
    """
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def served(tmp_path: Path) -> Path:
    """A served folder: the real sign-in pages beside a stand-in application.

    Args:
        tmp_path: The test's directory.

    Returns:
        The folder.
    """
    return stand_in_build(tmp_path / "interface")


def _session(config: Config) -> str:
    """Seed the owner and open them a session.

    Args:
        config: The configuration on a fresh data directory.

    Returns:
        The session's cookie value.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    services = build_app_services(config, _settings(), event_bus=EventBus())
    try:
        services.credentials.create_owner(
            email="owner@example.org",
            name="Owner",
            password="A long fallback password 42!",
            plex=OwnerPlexIdentity(plex_id=1, plex_uuid="owner", plex_username="owner"),
        )
        owner = services.credentials.owner_account_id()
        assert owner is not None
        return services.credentials.open_proven_session(owner, user_agent="test").session_token
    finally:
        services.close()


@pytest.fixture
def client(test_config: Config, served: Path) -> Iterator[TestClient]:
    """A client of the standalone server serving the folder, with no session.

    Args:
        test_config: The synthetic configuration.
        served: The served folder.

    Yields:
        The client, which follows no redirect.
    """
    app = build_standalone_v1_app(test_config, _settings(), event_bus=EventBus(), interface=served)
    with TestClient(app, follow_redirects=False) as opened:
        yield opened


@pytest.fixture
def signed_in(test_config: Config, client: TestClient) -> TestClient:
    """The client, carrying the owner's session.

    Args:
        test_config: The synthetic configuration.
        client: The client.

    Returns:
        The same client.
    """
    client.cookies.set(SESSION_COOKIE, _session(test_config))
    return client


def _every_address(served: Path) -> list[str]:
    """The address of every file of the served folder.

    Args:
        served: The folder.

    Returns:
        The addresses.
    """
    return sorted(f"/{path.relative_to(served).as_posix()}" for path in served.rglob("*") if path.is_file())


def _is_sign_in(body: str) -> bool:
    """Whether a body is the sign-in page.

    Args:
        body: The body.

    Returns:
        True when it carries the sign-in form.
    """
    return 'id="loginform"' in body


def _return_to(body: str) -> str:
    """The place a sign-in page returns to.

    Args:
        body: The sign-in page.

    Returns:
        The path.
    """
    found = re.search(r'data-return-to="([^"]*)"', body)
    assert found, "no return place on the page"
    return str(json.loads(html.unescape(found.group(1))))


@pytest.mark.parametrize(
    ("environment", "name", "identity", "suffix"),
    [
        ("prod", "TorrentMate", "/", ""),
        ("staging", "TorrentMate", "/", "-staging"),
        ("dev", "TorrentMate Design", "/?app=torrentmate-design", "-design"),
    ],
)
def test_each_environment_serves_its_own_application(
    test_config: Config,
    served: Path,
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    name: str,
    identity: str,
    suffix: str,
) -> None:
    """The process's environment names it everywhere a phone reads: page, document, manifest, icons."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    app = build_standalone_v1_app(test_config, _settings(), event_bus=EventBus(), interface=served)
    with TestClient(app) as client:
        sign_in = client.get("/", headers=_FRENCH).text
        manifest = client.get("/manifest.webmanifest", headers=_FRENCH).json()
        icon = client.get("/pwa-192.png").content
        offline = client.get("/offline.html", headers=_FRENCH).text
        client.cookies.set(SESSION_COOKIE, _session(test_config))
        document = client.get("/").text
        by_name = client.get("/index.html").text

    home_screen = f'name="apple-mobile-web-app-title" content="{name}"'
    assert f"<title>{name} — connexion</title>" in sign_in
    assert home_screen in sign_in
    assert (manifest["id"], manifest["name"]) == (identity, name)
    assert icon == (_WEBUI / "design" / "assets" / f"pwa-192{suffix}.png").read_bytes()
    assert ("maquette" in offline) is (environment == "dev")
    for page in (document, by_name):
        assert home_screen in page and f"<title>{name}</title>" in page


def test_the_public_list_is_the_one_written_here() -> None:
    """The list is closed: a file added to it, or an address pointed elsewhere, fails here.

    The sweeps below take their expectation from the list itself, so they cannot say what it may hold.
    """
    icons = "gate/{environment}/icons"
    assert dict(PUBLIC_FILES) == {
        "/boot/appearance.js": "boot/appearance.js",
        "/boot/service-worker-register.js": "boot/service-worker-register.js",
        "/boot/login-startup.js": "boot/login-startup.js",
        "/boot/sign-in.js": "boot/sign-in.js",
        "/boot/doors.js": "boot/doors.js",
        "/fonts/geist-variable.woff2": "fonts/geist-variable.woff2",
        "/login.css": "gate/login.css",
        "/host.css": "gate/host.css",
        "/sw.js": "sw.js",
        "/build.json": "build.json",
        "/favicon.svg": f"{icons}/favicon.svg",
        "/apple-touch-icon.png": f"{icons}/apple-touch-icon.png",
        "/pwa-192.png": f"{icons}/pwa-192.png",
        "/pwa-512.png": f"{icons}/pwa-512.png",
        "/maskable-192.png": f"{icons}/maskable-192.png",
        "/maskable-512.png": f"{icons}/maskable-512.png",
    }
    assert _WORDED == {"/manifest.webmanifest", "/offline.html"}


def test_the_public_list_alone_answers_a_visitor(client: TestClient, served: Path) -> None:
    """Every file of the folder asked with no cookie: what is not on the list answers 401."""
    answered = {address for address in _every_address(served) if client.get(address).status_code == 200}

    assert answered == {address for address in answered if address in PUBLIC_FILES}
    for address in _every_address(served):
        if address not in PUBLIC_FILES:
            assert client.get(address).status_code == 401, address


def test_every_public_file_answers_a_visitor(client: TestClient) -> None:
    """Each address of the list, and the two worded by language, answers with no session."""
    for address in (*PUBLIC_FILES, *_PER_LANGUAGE):
        answer = client.get(address)
        assert answer.status_code == 200, address
        assert answer.content, address
        assert answer.headers["cache-control"] == "no-store", address


def test_the_public_list_is_what_the_sign_in_page_and_the_worker_name(client: TestClient) -> None:
    """Nothing public that no page asks for: the list adds one script to what tm-design serves."""
    scripts = {address for address in PUBLIC_FILES if address.startswith("/boot/")}

    assert scripts == {
        "/boot/appearance.js",
        "/boot/service-worker-register.js",
        "/boot/login-startup.js",
        "/boot/sign-in.js",
        "/boot/doors.js",
    }
    assert scripts == set(re.findall(r'<script src="([^"]+)"', client.get("/").text))


def test_the_manifest_and_the_offline_page_follow_the_browser(client: TestClient) -> None:
    """French to a French browser, English to one that names neither."""
    assert client.get("/manifest.webmanifest", headers=_FRENCH).json()["lang"] == "fr"
    assert client.get("/manifest.webmanifest", headers={"Accept-Language": "de"}).json()["lang"] == "en"
    assert '<html lang="fr">' in client.get("/offline.html", headers=_FRENCH).text


@pytest.mark.parametrize("address", ["/", "/acquisition", "/media/tvdb/403245", "/media?lens=cat"])
def test_a_page_asked_with_no_session_is_the_sign_in_page(client: TestClient, address: str) -> None:
    """401, the sign-in page, never a byte of the application, the address kept for after."""
    answer = client.get(address)

    assert answer.status_code == 401
    assert _is_sign_in(answer.text)
    assert _DOCUMENT.decode() not in answer.text
    assert answer.headers["cache-control"] == "no-store"
    assert _return_to(answer.text) == address


def test_the_sign_in_page_speaks_the_browser_language(client: TestClient) -> None:
    """The two languages of the build's pages."""
    assert '<html lang="fr">' in client.get("/", headers=_FRENCH).text
    assert '<html lang="en">' in client.get("/", headers={"Accept-Language": "en-GB"}).text


def test_the_page_says_why_a_dead_session_ended(client: TestClient) -> None:
    """A cookie no session answers to: the page says it, in the interface's words."""
    client.cookies.set(SESSION_COOKIE, "a-session-nobody-holds")
    answer = client.get("/", headers=_FRENCH)

    assert answer.status_code == 401
    assert 'data-part="login/reason"' in answer.text


def test_the_page_says_that_the_access_was_cut(test_config: Config, signed_in: TestClient) -> None:
    """Reloaded by a person whose access was cut, the page says the cut, never an expired session."""
    services = build_app_services(test_config, _settings(), event_bus=EventBus())
    try:
        actor = services.sessions.resolve(signed_in.cookies[SESSION_COOKIE])
        assert actor is not None
        services.app_store.accounts.set_sign_in_allowed(actor.account_id, allowed=False, now=2.0)
        services.sessions.close(signed_in.cookies[SESSION_COOKIE])
    finally:
        services.close()
    words = json.loads((_WEBUI / "design" / "src" / "i18n" / "fr.json").read_text(encoding="utf-8"))["server"]["login"]

    page = signed_in.get("/", headers=_FRENCH).text

    assert html.escape(words["reasonDisabled"], quote=False) in page
    assert html.escape(words["reasonExpired"], quote=False) not in page


def test_a_refused_sign_in_comes_back_with_the_form_open_and_its_reason(client: TestClient) -> None:
    """``?refus=1`` shows the refusal; a known ``why`` says it instead."""
    refused = client.get("/?refus=1&next=%2Fmedia").text
    cut = client.get("/?refus=1&why=auth.access_disabled").text

    assert re.search(r'<form[^>]*id="loginform"', refused) and not re.search(r"<form hidden", refused)
    assert 'id="loginerr" hidden' not in refused
    assert _return_to(refused) == "/media"
    assert 'data-part="login/reason"' in cut
    assert 'data-part="login/reason"' not in refused


def test_a_dead_session_does_not_hide_a_refused_sign_in(client: TestClient) -> None:
    """A refused sign-in leaves the dead cookie: the page says the refusal, the form open, not « expired »."""
    client.cookies.set(SESSION_COOKIE, "a-session-nobody-holds")

    answer = client.get("/?refus=1&next=%2Fmedia", headers=_FRENCH).text

    assert not re.search(r"<form hidden", answer)
    assert 'id="loginerr" hidden' not in answer
    assert 'data-part="login/reason"' not in answer


def test_a_dead_session_does_not_hide_why_the_sign_in_was_refused(client: TestClient) -> None:
    """A cut account is told its access is disabled, not that its session expired."""
    client.cookies.set(SESSION_COOKIE, "a-session-nobody-holds")
    words = json.loads((_WEBUI / "design" / "src" / "i18n" / "fr.json").read_text(encoding="utf-8"))

    answer = client.get("/?refus=1&why=auth.access_disabled", headers=_FRENCH).text

    said = re.search(r'data-part="login/reason"[^>]*>([^<]*)<', answer)
    assert said is not None
    assert html.unescape(said.group(1)) == words["server"]["login"]["reasonDisabled"]


@pytest.mark.parametrize(
    "asked",
    ["//evil.example/x", "https://evil.example/", "/\\evil.example", "/medias", "/login", "/api/v1/auth/me"],
)
def test_the_return_place_is_an_address_the_interface_serves(client: TestClient, asked: str) -> None:
    """A foreign place, and an address v1 does not serve (the former app's), become the home."""
    answer = client.get("/", params={"refus": "1", "next": asked})

    assert _return_to(answer.text) == "/"


@pytest.mark.parametrize(
    "place",
    [
        "/media/../medias",
        "/media/%2e%2e/medias",
        "/media/.%2E/medias",
        "/media/../api",
        "/media/./medias",
        "/media/%2e/medias",
    ],
)
@pytest.mark.parametrize(("address", "through"), [("/?refus=1", "next"), ("/login", "redirect")])
def test_a_dot_segment_is_never_returned_to(client: TestClient, address: str, through: str, place: str) -> None:
    """A browser resolves the dots after the check: the place is the home, whatever it matched before."""
    answer = client.get(f"{address}{'&' if '?' in address else '?'}{urlencode({through: place})}")

    assert _return_to(answer.text) == "/"


@pytest.mark.parametrize("address", ["/medias", "/control", "/pipeline"])
def test_a_former_address_is_not_found_and_redirects_nowhere(client: TestClient, served: Path, address: str) -> None:
    """A visitor gets the sign-in page returning home, under 404: no redirect, no dead end."""
    answer = client.get(address)

    assert answer.status_code == 404
    assert "location" not in answer.headers
    assert _is_sign_in(answer.text)
    assert _return_to(answer.text) == "/"


def test_a_former_address_signed_in_is_the_application_under_not_found(signed_in: TestClient) -> None:
    """The application draws its own not-found page, which links home."""
    answer = signed_in.get("/medias")

    assert answer.status_code == 404
    assert "location" not in answer.headers
    assert answer.content == _DOCUMENT


@pytest.mark.parametrize("address", ["/api/health", "/api/auth/login", "/api", "/api/v1"])
def test_the_former_api_is_not_found(signed_in: TestClient, address: str) -> None:
    """Never the document nor the sign-in page under ``/api``."""
    answer = signed_in.get(address)

    assert answer.status_code == 404
    assert "location" not in answer.headers
    assert not answer.content.startswith(b"<!doctype")


def test_signed_in_a_deep_address_gives_the_document(signed_in: TestClient) -> None:
    """Every page and screen address, an encoded slash in a segment included."""
    for address in ("/", "/acquisition", "/media/tvdb/403245", "/resolution/A%2FB.2026"):
        answer = signed_in.get(address)
        assert answer.status_code == 200, address
        assert answer.content == _DOCUMENT, address
        assert answer.headers["cache-control"] == "no-store", address


def test_signed_in_the_bundle_is_cached_for_good_and_the_worker_never(signed_in: TestClient) -> None:
    """A hashed name never changes its bytes; the document and the worker may at any deploy."""
    bundle = signed_in.get("/vite/app-Ab12.js")

    assert bundle.status_code == 200 and bundle.content == BUNDLE
    assert bundle.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert signed_in.get("/sw.js").headers["cache-control"] == "no-store"
    assert signed_in.get("/index.html").headers["cache-control"] == "no-store"
    assert signed_in.get("/vite/absent.js").status_code == 404
    assert signed_in.get("/assets/posters/x.webp").status_code == 404


@pytest.mark.parametrize(
    ("asked", "returns"),
    [
        ("/login", "/"),
        ("/login?redirect=%2Facquisition", "/acquisition"),
        ("/login?redirect=%2Fmedias", "/"),
        ("/login?redirect=%2Flogin", "/"),
        ("/login?redirect=https%3A%2F%2Fevil.example%2F", "/"),
        ("/login?redirect=%2F%2Fevil.example%2Fmedia", "/"),
    ],
)
def test_the_sign_in_address_is_the_sign_in_page(client: TestClient, asked: str, returns: str) -> None:
    """A page of the former application reloads here signed out: never not found, no redirect.

    Its ``redirect`` is returned to only when the interface serves it.
    """
    answer = client.get(asked)

    assert answer.status_code == 401
    assert "location" not in answer.headers
    assert _is_sign_in(answer.text)
    assert _return_to(answer.text) == returns


def test_the_sign_in_address_signed_in_goes_to_the_root(signed_in: TestClient) -> None:
    """Someone already signed in has nothing to do on it."""
    answer = signed_in.get("/login")

    assert (answer.status_code, answer.headers["location"]) == (303, "/")


def test_a_revoked_session_gets_what_a_visitor_gets(test_config: Config, signed_in: TestClient, served: Path) -> None:
    """Signed out, the same cookie opens nothing but the public list."""
    assert signed_in.get("/").status_code == 200
    token = signed_in.cookies[SESSION_COOKIE]
    services = build_app_services(test_config, _settings(), event_bus=EventBus())
    try:
        services.sessions.close(token)
    finally:
        services.close()

    assert signed_in.get("/").status_code == 401
    for address in _every_address(served):
        if address not in PUBLIC_FILES:
            assert signed_in.get(address).status_code == 401, address


@pytest.mark.parametrize(
    "address",
    [
        "/vite/%2e%2e/%2e%2e/secret.txt",
        "/%2e%2e/secret.txt",
        "/vite/..%2f..%2fsecret.txt",
        "/boot/%2e%2e/%2e%2e/secret.txt",
    ],
)
def test_a_path_that_leaves_the_folder_reads_nothing(
    signed_in: TestClient, client: TestClient, served: Path, address: str
) -> None:
    """Signed in or not, nothing outside the served folder is read."""
    (served.parent / "secret.txt").write_text("outside the folder", encoding="utf-8")

    answer = signed_in.get(address)

    assert b"outside the folder" not in answer.content


def test_a_visitor_learns_nothing_of_what_lies_outside_the_folder(client: TestClient, served: Path) -> None:
    """A file outside the folder answers as a file that does not exist: no oracle of the machine's files."""
    (served.parent / "secret.txt").write_text("outside the folder", encoding="utf-8")

    present = client.get("/%2e%2e/secret.txt")
    absent = client.get("/%2e%2e/absent.txt")

    assert present.status_code == absent.status_code == 404


@pytest.mark.parametrize("address", ["/%00", "/vite/%00.js", "/" + "a" * 4000, "/vite/" + "a" * 4000])
def test_an_address_no_file_system_takes_is_answered(signed_in: TestClient, address: str) -> None:
    """A NUL byte or a name too long is an address like another, never a server error."""
    assert signed_in.get(address).status_code == 404


@pytest.mark.parametrize("address", ["//[x", "//[", "//a]b"])
def test_a_network_looking_address_with_no_session_is_the_sign_in_page(client: TestClient, address: str) -> None:
    """The request's own target is a path, never parsed as a URL: no server error, and home."""
    answer = client.get(f"http://testserver{address}")

    assert answer.status_code == 404
    assert _is_sign_in(answer.text)
    assert _return_to(answer.text) == "/"
    assert "content-security-policy" in answer.headers


@pytest.mark.parametrize(
    ("address", "status"),
    [("/%00", 404), ("/vite/%00.js", 401), ("/" + "a" * 4000, 404), ("/vite/" + "a" * 4000, 401)],
)
def test_an_address_no_file_system_takes_is_answered_to_a_visitor(
    client: TestClient, address: str, status: int
) -> None:
    """Signed out too, never a server error."""
    assert client.get(address).status_code == status


def test_a_link_that_leaves_the_folder_is_not_followed(signed_in: TestClient, served: Path) -> None:
    """The copy follows the build's links into real files: a link left in the folder reads nothing outside."""
    (served.parent / "secret.txt").write_text("outside the folder", encoding="utf-8")
    (served / "vite" / "linked.js").symlink_to(served.parent / "secret.txt")

    assert signed_in.get("/vite/linked.js").status_code == 404


def test_an_incomplete_folder_is_refused_at_start(test_config: Config, tmp_path: Path) -> None:
    """A folder that is no published build is refused before the process serves anything."""
    (tmp_path / "empty").mkdir()

    with pytest.raises(FileNotFoundError):
        build_standalone_v1_app(test_config, _settings(), event_bus=EventBus(), interface=tmp_path / "empty")


@pytest.mark.parametrize(
    "header",
    ["fr-FR,fr;q=0.9,en;q=0.8", "de-DE,de;q=0.9,fr;q=0.8", "en;q=0.2, fr;q=0.9", "fr;q=0", "fr;q=x", "", None],
)
def test_the_language_is_picked_as_the_design_host_picks_it(header: str | None) -> None:
    """One rule, two hosts: the answers are held equal."""
    from personalscraper.http_v1.interface import request_language

    design_host = gate_pages().composer(_WEBUI / "design")

    assert request_language(header) == design_host.request_language(header)


@pytest.mark.parametrize(
    "asked",
    [
        "/",
        "/media?refus=1&why=x&next=%2Facquisition",
        "/media?lens=cat&refus=1",
        "/?next=%2F%2Fevil.example",
        "/?next=https%3A%2F%2Fevil.example",
        "//evil.example",
        "/ok%0d%0a",
        "/resolution/A%2FB?panel=x%3Ay",
        "/" + "a" * 3000,
    ],
)
def test_the_return_place_is_read_as_the_design_host_reads_it(asked: str) -> None:
    """Before the served-address rule, the same place on both hosts."""
    from personalscraper.http_v1.interface import return_target

    design_host = gate_pages().composer(_WEBUI / "design")

    assert return_target(asked) == design_host.v1_door.return_target(asked)


_SHA = "0123456789abcdef0123456789abcdef01234567"
_HEADED = b"<!doctype html><html><head><title>TorrentMate</title></head><body></body></html>"


def _identity_of(body: str) -> dict[str, object] | None:
    """The identity a document publishes for the drawer.

    Args:
        body: The document.

    Returns:
        The payload, or None when the document publishes none.
    """
    found = re.search(r'<script type="application/json" id="served-identity">(.*?)</script>', body)
    return None if found is None else json.loads(found.group(1))


def _document_served_by(
    test_config: Config, served: Path, monkeypatch: pytest.MonkeyPatch, *, environment: str, commit: str
) -> list[str]:
    """The document as a signed-in visitor of a deployed process reads it.

    Args:
        test_config: The synthetic configuration.
        served: The served folder.
        monkeypatch: Pytest monkeypatch fixture.
        environment: The process's environment.
        commit: What the deploy stamped.

    Returns:
        The document, asked at a deep address and by its file's name.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    monkeypatch.setattr(composition, "BUILD_INFO", BuildInfo(version="1.0.0", commit=commit))
    (served / "gate" / environment / "index.html").write_bytes(_HEADED)
    app = build_standalone_v1_app(test_config, _settings(), event_bus=EventBus(), interface=served)
    with TestClient(app) as client:
        client.cookies.set(SESSION_COOKIE, _session(test_config))
        return [client.get(address).text for address in ("/media", "/index.html")]


@pytest.mark.parametrize(
    ("environment", "commit", "branch"),
    [
        ("prod", _SHA, "prod"),
        ("staging", f"staging @ {_SHA}", "staging"),
    ],
)
def test_the_document_publishes_the_commit_it_serves(
    test_config: Config,
    served: Path,
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    commit: str,
    branch: str,
) -> None:
    """The drawer's version block reads the branch and the commit the deploy stamped."""
    for body in _document_served_by(test_config, served, monkeypatch, environment=environment, commit=commit):
        assert _identity_of(body) == {"branch": branch, "detached": False, "commit": _SHA[:9], "dirty": False}
        assert body.index('id="served-identity"') < body.index("</head>")


@pytest.mark.parametrize("commit", ["dev", "", "not a commit"])
def test_a_process_no_deploy_stamped_publishes_no_identity(
    test_config: Config, served: Path, monkeypatch: pytest.MonkeyPatch, commit: str
) -> None:
    """Nothing rather than a plausible value: the drawer then says the identity is unavailable."""
    for body in _document_served_by(test_config, served, monkeypatch, environment="prod", commit=commit):
        assert body.encode() == _HEADED


def test_a_stamp_cannot_close_the_element_that_carries_it(
    test_config: Config, served: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A branch name may hold ``<`` and ``/``: it stays inside the JSON element."""
    branch = "</script><img src=x>"
    body = _document_served_by(test_config, served, monkeypatch, environment="staging", commit=f"{branch} @ {_SHA}")[0]
    assert "<img" not in body
    identity = _identity_of(body)
    assert identity is not None and identity["branch"] == branch


def test_the_element_is_the_one_the_application_reads() -> None:
    """The server writes the element ``lib/served-identity.ts`` looks for."""
    reader = (_WEBUI / "design" / "src" / "lib" / "served-identity.ts").read_text(encoding="utf-8")
    assert 'const IDENTITY_ELEMENT = "served-identity";' in reader
    assert 'id="served-identity"' in identity_element(f"staging @ {_SHA}", "staging").decode()
