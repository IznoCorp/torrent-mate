"""yt-dlp wrapper: one address downloaded, tried again once when the refusal is a passing one.

Provides:
- ``CookieConfig``: reads YOUTUBE_COOKIES_FILE / YOUTUBE_COOKIES_FROM_BROWSER
  from env, validates filesystem permissions (APFS-only, mode 600 check).
- ``YtdlpDownloader``: calls ``yt_dlp.YoutubeDL(opts).download([url])``.
- ``DownloadResult``: typed result with status, output path, error message.

What a refusal says decides what follows. A 403 on the video's data comes and goes on the same video
(measured on 2026-12-29: five trailers refused that way in the night all came at the next try): the
address is extracted afresh and tried once more. « Not a bot » is said to the machine, not to the video:
it is reported as such and never insisted on. The rest (removed, private, age-restricted) is the video's.

yt-dlp is invoked via its Python API only — no subprocess, no shell interpolation. It runs YouTube's
challenges itself with the ``yt-dlp-ejs`` scripts and whichever JavaScript runtime the machine has.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
import shutil
import signal
import stat
import sysconfig
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError

from personalscraper.logger import get_logger

logger = get_logger(__name__)

# The system disk's roots, macOS and Linux — cookie files must live here for security.
# /private is included because macOS symlinks /tmp → /private/tmp and /var → /private/var;
# path.resolve() dereferences the symlink, so we must also recognise the canonical prefix.
_APFS_NATIVE_PREFIXES = ("/Users", "/home", "/root", "/opt", "/private", "/tmp", "/var")

# What yt-dlp says when YouTube refuses the machine. « Sign in to confirm your age » or « Private video.
# Sign in if… » is about one video, and is not of them.
_BOT_DETECTION_PHRASES = ("not a bot", "http error 429", "too many requests", "rate-limited")

# The JavaScript runtimes yt-dlp may use, found on the PATH or beside the interpreter, in its own order.
_JS_RUNTIMES = ("deno", "node", "bun", "quickjs")

# The distribution of the challenge scripts, and what yt-dlp's own metadata says of the version it runs.
_SOLVER_PACKAGE = "yt-dlp-ejs"
_SOLVER_WANTED = re.compile(rf"{_SOLVER_PACKAGE}==(\d+\.\d+)")

# Before a refused address is tried again, and the least time worth leaving to that second try.
_SECOND_TRY_WAIT_SEC = 3
_SECOND_TRY_LEAST_SEC = 20

# Default wall-clock timeout for a single download attempt (DESIGN §12).
_DEFAULT_WALL_CLOCK_SEC = 180

# Prefix of the work folder a download runs in, outside the library (row 650).
_WORK_PREFIX = "tm-trailer-"

# Default max filesize cap; overridden by caller via max_filesize_bytes constructor arg.
# 500 MiB is a safe ceiling for trailer-quality clips.
_DEFAULT_MAX_FILESIZE_BYTES = 500 * 1024 * 1024


def _is_apfs_native(path: Path) -> bool:
    """Return True if path lives on an APFS-native volume (not NTFS/macFUSE).

    Checks whether the path starts with known APFS-native mount prefixes.
    On NTFS/macFUSE mounts, permission bits are not enforced, so cookie files
    must not be placed there.

    Args:
        path: Absolute path to check.

    Returns:
        True if the path is on an APFS-native volume.
    """
    path_str = str(path.resolve())
    return any(path_str.startswith(prefix) for prefix in _APFS_NATIVE_PREFIXES)


def is_machine_refusal(message: str) -> bool:
    """Return True if the error message indicates YouTube bot-detection.

    Args:
        message: Exception message string to check.

    Returns:
        True if any known bot-detection phrase is present (case-insensitive).
    """
    lower = message.lower()
    return any(phrase in lower for phrase in _BOT_DETECTION_PHRASES)


def _shape_refused(info: Mapping[str, Any]) -> str | None:
    """Say why a video's shape is not a trailer's: a YouTube Short, or a picture taller than wide.

    Args:
        info: What yt-dlp read of it, before anything is downloaded.

    Returns:
        The reason, or ``None``.
    """
    if info.get("media_type") == "short":
        return "a YouTube Short"
    width, height = info.get("width"), info.get("height")
    if width and height and height > width:
        return f"a vertical video ({width}x{height})"
    return None


def missing_solver() -> str | None:
    """Name what yt-dlp lacks to solve YouTube's challenges: without it, some formats are refused.

    yt-dlp ignores scripts whose major or minor version is not the one it names: those lack as well.

    Returns:
        ``"yt-dlp-ejs"`` (the scripts), with the version wanted when another one is installed,
        ``"javascript runtime"``, or ``None`` when it has both.
    """
    try:
        installed = importlib.metadata.version(_SOLVER_PACKAGE)
    except importlib.metadata.PackageNotFoundError:
        return _SOLVER_PACKAGE
    named = _SOLVER_WANTED.search(" ".join(importlib.metadata.requires("yt-dlp") or ()))
    if named is not None and installed.split(".")[:2] != named[1].split("."):
        return f"{_SOLVER_PACKAGE} {named[1]}"
    beside = sysconfig.get_path("scripts")
    names = [name if name != "quickjs" else "qjs" for name in _JS_RUNTIMES]
    found = any(shutil.which(name) or shutil.which(name, path=beside) for name in names)
    return None if found else "javascript runtime"


class _WallClockTimeout(Exception):
    """Raised by the SIGALRM handler when the wall-clock timeout fires."""


def _raise_wall_clock_timeout(signum: int, frame: object) -> None:
    """SIGALRM handler — raises _WallClockTimeout to abort the download.

    Args:
        signum: Signal number (unused — always SIGALRM).
        frame: Current stack frame (unused).

    Raises:
        _WallClockTimeout: Always.
    """
    raise _WallClockTimeout("wall-clock timeout")


class CookieError(Exception):
    """Raised when cookie configuration is invalid or insecure."""


@dataclass(frozen=True, slots=True)
class CookieConfig:
    """Cookie authentication configuration for yt-dlp.

    Exactly one of ``cookie_file`` and ``cookie_from_browser`` must be set;
    the dual-empty case has no meaning (callers should pass ``None`` instead
    of a CookieConfig). The mutual-exclusion check runs at construction so
    the dual-source ambiguity never reaches yt-dlp.

    Attributes:
        cookie_file: Path to a static Netscape-format cookies.txt, or None.
        cookie_from_browser: Browser profile name for live extraction, or None.
    """

    cookie_file: Path | None
    cookie_from_browser: str | None

    def __post_init__(self) -> None:
        """Enforce mutual exclusion between cookie sources.

        Raises:
            CookieError: If both fields are set or both are None.
        """
        has_file = self.cookie_file is not None
        has_browser = self.cookie_from_browser is not None
        if has_file and has_browser:
            raise CookieError(
                "CookieConfig accepts at most one of cookie_file / cookie_from_browser",
            )
        if not has_file and not has_browser:
            raise CookieError(
                "CookieConfig requires one of cookie_file / cookie_from_browser; "
                "callers should pass None instead of an empty CookieConfig",
            )

    @classmethod
    def from_env(cls) -> CookieConfig | None:
        """Build CookieConfig from Settings (.env-loaded) or process env.

        Reads ``settings.youtube_cookies_file`` and
        ``settings.youtube_cookies_from_browser`` first (so values from a
        ``.env`` file load via pydantic-settings), then falls back to raw env
        vars for backward compatibility with explicit ``os.environ`` overrides.

        Priority: YOUTUBE_COOKIES_FILE > YOUTUBE_COOKIES_FROM_BROWSER > None.

        Returns:
            CookieConfig if any value is set, None otherwise.

        Raises:
            CookieError: If YOUTUBE_COOKIES_FILE is set but the file does not
                exist, or is on an NTFS/macFUSE volume.
        """
        # Settings is the canonical source — it auto-loads .env via pydantic-settings.
        # Falling back to os.getenv preserves the contract for callers who prefer to set
        # the env var directly (CI, tests with monkeypatch.setenv).
        from personalscraper.config import get_settings  # noqa: PLC0415

        try:
            settings = get_settings()
        except (ImportError, ValidationError) as exc:
            # Settings construction can fail when .env parsing breaks or a required
            # field is malformed. Log loud enough to surface the misconfig but fall
            # back to bare env so cookies aren't silently disabled.
            logger.debug(
                "cookie_config_settings_unavailable",
                error=str(exc),
                error_type=type(exc).__name__,
            )
            file_path_str = os.getenv("YOUTUBE_COOKIES_FILE")
            browser = os.getenv("YOUTUBE_COOKIES_FROM_BROWSER")
        else:
            file_path_str = settings.youtube_cookies_file or os.getenv("YOUTUBE_COOKIES_FILE")
            browser = settings.youtube_cookies_from_browser or os.getenv("YOUTUBE_COOKIES_FROM_BROWSER")

        if file_path_str:
            cookie_file = Path(file_path_str)
            if not cookie_file.exists():
                raise CookieError(f"YOUTUBE_COOKIES_FILE not found: {cookie_file}")
            if not _is_apfs_native(cookie_file):
                raise CookieError(
                    f"YOUTUBE_COOKIES_FILE is on an NTFS/macFUSE volume — "
                    f"cookie files must reside on APFS-native storage for security. "
                    f"Got: {cookie_file}"
                )
            # Warn if permissions are not 600 (POSIX only — NTFS mounts report 0o777 anyway,
            # but we already rejected NTFS paths above).
            try:
                mode = cookie_file.stat().st_mode & 0o777
                if mode != stat.S_IRUSR | stat.S_IWUSR:
                    logger.warning(
                        "cookie_file_permissions_loose",
                        path=str(cookie_file),
                        mode=oct(mode),
                        recommended="600",
                    )
            except OSError as exc:
                # NTFS/macFUSE-style mounts don't expose mode bits reliably.
                # Log at DEBUG so a permission audit can still see the failure.
                logger.debug(
                    "cookie_file_stat_failed",
                    path=str(cookie_file),
                    error=str(exc),
                )
            return cls(cookie_file=cookie_file, cookie_from_browser=None)

        if browser:
            return cls(cookie_file=None, cookie_from_browser=browser)

        return None


class DownloadStatus(Enum):
    """Status codes for a yt-dlp download attempt."""

    SUCCESS = "success"
    BOT_DETECTED = "bot_detected"
    YTDLP_ERROR = "ytdlp_error"
    HTTP_ERROR = "http_error"
    NOT_A_TRAILER = "not_a_trailer"


@dataclass
class DownloadResult:
    """Result of a single yt-dlp download attempt.

    Attributes:
        status: Outcome of the download.
        output_path: Local path to the downloaded file, or None on failure.
        error_message: Human-readable error string, or None on success.
    """

    status: DownloadStatus
    output_path: Path | None = None
    error_message: str | None = None


class YtdlpDownloader:
    """yt-dlp Python API wrapper with cookie handling and one second try.

    Downloads a single video URL to a given output path. A 403 on the data is tried
    again once from a fresh extraction; a refusal of the machine, once without the
    cookies when some were given. Both tries share one time limit. Never raises —
    always returns a DownloadResult.

    A SIGALRM-based wall-clock timeout (Unix only) guards against hung downloads.
    On non-Unix platforms the alarm is skipped; socket_timeout_sec acts as a
    best-effort fallback.

    Args:
        output_dir: Directory where downloaded files are written.
        ytdlp_format: yt-dlp format selector string (e.g. ``"best[ext=mp4]/best"``).
        socket_timeout_sec: Network socket timeout in seconds.
        retries: Number of HTTP retries passed to yt-dlp.
        cookie_config: Optional cookie authentication configuration.
        max_filesize_bytes: Maximum allowed download size in bytes. Passed to yt-dlp
            as ``max_filesize``. Caller wires this from
            ``config.trailers.filters.max_filesize_mb`` × 1 MiB.
        max_wall_clock_sec: Wall-clock SIGALRM timeout for one address, its second try
            included (Unix only). On Windows the alarm is skipped; ``socket_timeout_sec``
            provides best-effort protection. NOTE: SIGALRM only fires on the main
            thread, so calling ``download()`` from a worker thread silently disables
            the wall-clock guard.
        ffmpeg: Required on PATH for multi-stream formats (separate video+audio).
            Construction logs a warning when missing; single-stream formats still
            work without it.
    """

    def __init__(
        self,
        output_dir: Path,
        ytdlp_format: str,
        socket_timeout_sec: int,
        retries: int,
        cookie_config: CookieConfig | None,
        max_filesize_bytes: int = _DEFAULT_MAX_FILESIZE_BYTES,
        max_wall_clock_sec: int = _DEFAULT_WALL_CLOCK_SEC,
        work_root: Path | None = None,
    ) -> None:
        """Initialise the downloader and check for ffmpeg on PATH.

        Args:
            output_dir: Directory where downloaded files are written.
            ytdlp_format: yt-dlp format selector string.
            socket_timeout_sec: Network socket timeout in seconds.
            retries: Number of HTTP retries passed to yt-dlp.
            cookie_config: Optional cookie authentication configuration.
            max_filesize_bytes: Maximum download size cap passed to yt-dlp.
            max_wall_clock_sec: SIGALRM wall-clock timeout (Unix only).
            work_root: Where each download makes its work folder (``tm-trailer-*``); the system's
                temporary directory when ``None``. Never a folder of the library.
        """
        self._work_root = work_root
        self._output_dir = output_dir
        self._ytdlp_format = ytdlp_format
        self._socket_timeout_sec = socket_timeout_sec
        self._retries = retries
        self._cookie_config = cookie_config
        self._max_filesize_bytes = max_filesize_bytes
        self._max_wall_clock_sec = max_wall_clock_sec

        # Check ffmpeg availability once at construction time.
        # Multi-stream downloads (separate video + audio tracks) require ffmpeg for merging.
        # Single-stream formats (e.g. "worst[ext=mp4]") still work without it.
        if shutil.which("ffmpeg") is None:
            logger.warning("ytdlp_ffmpeg_missing", hint="brew install ffmpeg / apt-get install ffmpeg")

    def _build_opts(self, output_path: Path, include_cookies: bool = True) -> dict[str, Any]:
        """Build the yt-dlp options dict for a download attempt.

        Args:
            output_path: Destination file path for the downloaded video.
            include_cookies: Whether to include cookie options from ``cookie_config``.

        Returns:
            A dict suitable for passing to ``yt_dlp.YoutubeDL(opts)``.
        """
        # yt-dlp interprets the outtmpl extension as part of the FILENAME, not as
        # the desired container — it always appends the actual format extension
        # ("webm", "mkv"…). Passing "<name>-trailer.mp4" thus yields
        # "<name>-trailer.mp4.webm" when the format negotiates to webm. Strip the
        # caller's extension and let yt-dlp inject the merged container ext via
        # %(ext)s, then pin merge_output_format=mp4 so ffmpeg always remuxes to a
        # Plex/Kodi-friendly .mp4. final_ext is yt-dlp's authoritative hint for
        # the post-merge extension.
        outtmpl = f"{output_path.with_suffix('')}.%(ext)s"
        opts: dict[str, Any] = {
            "format": self._ytdlp_format,
            "outtmpl": outtmpl,
            "merge_output_format": "mp4",
            "final_ext": "mp4",
            "socket_timeout": self._socket_timeout_sec,
            "retries": self._retries,
            "max_filesize": self._max_filesize_bytes,
            "js_runtimes": {name: {} for name in _JS_RUNTIMES},
            "quiet": True,
            # Forward yt-dlp warnings; we already silence the progress bar via `quiet`.
            "no_warnings": False,
        }

        if include_cookies and self._cookie_config is not None:
            if self._cookie_config.cookie_file is not None:
                opts["cookiefile"] = str(self._cookie_config.cookie_file)
            elif self._cookie_config.cookie_from_browser is not None:
                # yt-dlp expects a tuple: (browser_name,) or (browser_name, profile)
                opts["cookiesfrombrowser"] = (self._cookie_config.cookie_from_browser,)

        return opts

    def _attempt_download(self, url: str, output_path: Path, opts: dict[str, Any], within_sec: int) -> None:
        """Execute a single yt-dlp download call with a wall-clock timeout guard.

        Uses SIGALRM on Unix platforms for a hard wall-clock cutoff. On non-Unix
        platforms (Windows), the alarm is skipped and socket_timeout provides
        best-effort protection.

        Args:
            url: Video URL to download.
            output_path: Destination file path (passed via opts["outtmpl"]).
            opts: yt-dlp options dict.
            within_sec: The seconds it may take.

        Raises:
            _WallClockTimeout: When the SIGALRM fires before yt-dlp finishes.
            Exception: Any exception raised by yt-dlp itself (e.g. DownloadError).
        """
        import yt_dlp  # lazy import — yt-dlp is a runtime-only dependency

        has_sigalrm = hasattr(signal, "SIGALRM")
        old_handler: Any = signal.SIG_DFL

        if has_sigalrm:
            # Install the timeout handler and arm the alarm.
            old_handler = signal.signal(signal.SIGALRM, _raise_wall_clock_timeout)
            signal.alarm(within_sec)

        try:
            with yt_dlp.YoutubeDL(cast("Any", opts)) as ydl:
                ydl.download([url])
        finally:
            if has_sigalrm:
                # Disarm the alarm regardless of outcome and restore the previous handler.
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old_handler)

    def _verify_output(self, output_path: Path) -> DownloadResult | None:
        """Verify the expected output file exists and is non-empty.

        Also probes the parent directory for a sibling with a different extension
        (diagnostic only — indicates ffmpeg-merge failure, e.g. ``.webm`` left
        behind when the merge step did not produce ``.mp4``). Returns a
        ``YTDLP_ERROR`` result if the file is absent or empty (size <= 0), or
        ``None`` when the file looks good (callers proceed to declare ``SUCCESS``).
        The configurable size threshold is enforced separately by
        ``placement.trailer_exists()``.

        Args:
            output_path: The expected output path (e.g. ``name-trailer.mp4``).

        Returns:
            ``None`` if the file exists and is non-empty.
            A ``DownloadResult(YTDLP_ERROR)`` otherwise.
        """
        if not output_path.exists():
            # Check for a sibling with a different extension — ffmpeg-merge failure
            # leaves the raw stream (e.g. ``.webm``) while reporting success.
            stem = output_path.with_suffix("").name
            siblings = [p for p in output_path.parent.glob(f"{stem}.*") if p.suffix != output_path.suffix]
            if siblings:
                got_ext = siblings[0].suffix
                msg = (
                    f"downloaded file extension mismatch (got {got_ext}, "
                    f"expected {output_path.suffix}); ffmpeg merge failed"
                )
            else:
                msg = "downloaded file missing"
            logger.warning("ytdlp_output_verification_failed", output_path=str(output_path), reason=msg)
            return DownloadResult(status=DownloadStatus.YTDLP_ERROR, error_message=msg)

        # File exists — check minimum size.
        actual_size = output_path.stat().st_size
        if actual_size <= 0:
            msg = f"downloaded file is empty (size={actual_size})"
            logger.warning("ytdlp_output_verification_failed", output_path=str(output_path), reason=msg)
            return DownloadResult(status=DownloadStatus.YTDLP_ERROR, error_message=msg)

        return None

    def download(
        self,
        url: str,
        output_path: Path,
        before_placing: Callable[[], None] | None = None,
        refuse: Callable[[str, float | None], str | None] | None = None,
    ) -> DownloadResult:
        """Download a video from url to output_path, through a work folder outside the library (row 650).

        yt-dlp writes its fragments, its ``.part`` files and the streams it merges beside its
        output. Written in the media folder, a failed download left a second video there, which
        blocks the medium's filing, and the sweep that removed them by name removed a trailer
        already there under another extension. The download now runs in a work folder of its
        own, under the system's temporary directory (or ``work_root``); only the finished
        trailer is copied into the media folder, never over a file that is there; the work
        folder is removed on every way out, a raise included.

        Never raises by itself — returns DownloadResult; what *before_placing* and *refuse* raise is let through.

        Args:
            url: YouTube (or other yt-dlp-supported) video URL.
            output_path: Destination file path for the downloaded video.
            before_placing: Called once the trailer is whole, before anything is written in the media folder; what it
                raises is let through, and nothing is written.
            refuse: Told the video's title and length in seconds before anything is downloaded; the reason it
                answers leaves the video there.

        Returns:
            DownloadResult with status and optional path or error message.
        """
        try:
            work = Path(tempfile.mkdtemp(prefix=_WORK_PREFIX, dir=self._work_root))
        except OSError as exc:
            logger.warning("ytdlp_work_dir_failed", url=url, error=str(exc))
            return DownloadResult(status=DownloadStatus.YTDLP_ERROR, error_message=f"no work folder: {exc}")
        try:
            staged = work / output_path.name
            result = self._download_staged(url, staged, refuse)
            if result.status is not DownloadStatus.SUCCESS or result.output_path is None:
                return result
            if before_placing is not None:
                before_placing()
            return self._place(result.output_path, output_path)
        finally:
            try:
                shutil.rmtree(work)
            except OSError as exc:
                # Outside the library: what is left blocks no filing; said so that it is cleaned.
                logger.warning("ytdlp_work_dir_left", path=str(work), error=str(exc))

    def _place(self, staged: Path, output_path: Path) -> DownloadResult:
        """Copy the finished trailer into its media folder, never over anything already there.

        The file is created exclusively: a trailer (or anything else) already at *output_path* is
        kept and the download is answered as failed. A copy that fails or comes out short removes
        only the file this call created, and the ``Trailers`` folder this call created when it is
        left empty (an empty one blocks the dispatch at verify). A failure before the exclusive
        create (the staged trailer unreadable, the create refused) created no file: whatever stands
        at *output_path* then is not this call's and stays.

        Args:
            staged: The finished trailer, in the work folder.
            output_path: Its place in the media folder.

        Returns:
            ``SUCCESS`` with *output_path*, or ``YTDLP_ERROR`` naming what refused.
        """
        folder = output_path.parent
        made_folder = False
        created = False
        try:
            if not folder.is_dir():
                folder.mkdir(parents=True)
                made_folder = True
            with staged.open("rb") as source, output_path.open("xb") as target:
                created = True
                shutil.copyfileobj(source, target)
        except OSError as exc:
            if isinstance(exc, FileExistsError) and not created:
                logger.warning("ytdlp_output_already_there", output_path=str(output_path))
                self._withdraw(None, folder if made_folder else None)
                return DownloadResult(
                    status=DownloadStatus.YTDLP_ERROR, error_message="a file is already at the output"
                )
            logger.warning("ytdlp_place_failed", output_path=str(output_path), error=str(exc))
            self._withdraw(output_path if created else None, folder if made_folder else None)
            return DownloadResult(status=DownloadStatus.YTDLP_ERROR, error_message=f"trailer not placed: {exc}")
        try:
            whole = output_path.stat().st_size == staged.stat().st_size
        except OSError as exc:
            logger.warning("ytdlp_place_unread", output_path=str(output_path), error=str(exc))
            whole = False
        if not whole:
            self._withdraw(output_path, folder if made_folder else None)
            return DownloadResult(status=DownloadStatus.YTDLP_ERROR, error_message="trailer copied short")
        logger.info("ytdlp_trailer_placed", output_path=str(output_path))
        return DownloadResult(status=DownloadStatus.SUCCESS, output_path=output_path)

    @staticmethod
    def _withdraw(created: Path | None, made_folder: Path | None) -> None:
        """Remove the partial trailer this download created, and the folder it created for it.

        Args:
            created: The file :meth:`_place` created exclusively (nothing was there before), or ``None``
                when it created none: a file standing at the output is then left alone.
            made_folder: The ``Trailers`` folder :meth:`_place` created, or ``None`` when it was there.
        """
        if created is not None:
            try:
                created.unlink(missing_ok=True)
            except OSError as exc:
                logger.error("ytdlp_partial_trailer_left", path=str(created), error=str(exc))
                return
        if made_folder is None:
            return
        try:
            # ``rmdir`` refuses a folder that holds anything.
            made_folder.rmdir()
        except OSError as exc:
            logger.warning("ytdlp_trailers_dir_kept", path=str(made_folder), error=str(exc))

    def _download_staged(
        self,
        url: str,
        output_path: Path,
        refuse: Callable[[str, float | None], str | None] | None = None,
    ) -> DownloadResult:
        """Run yt-dlp against a path of the work folder, twice at most.

        The second try is for a refusal that may pass: a 403 on the data (from a fresh extraction, in a
        folder of its own so that nothing of the first is resumed), or a refusal of the machine met with
        cookies (without them). After each successful yt-dlp call, verifies that the expected output file
        exists and is non-empty (C3). Whatever yt-dlp leaves goes with the work folder (:meth:`download`).

        Args:
            url: YouTube (or other yt-dlp-supported) video URL.
            output_path: The trailer's path in the work folder.
            refuse: What judges the video, as :meth:`download` takes it.

        Returns:
            DownloadResult with status and optional path or error message.
        """
        ends_at = time.monotonic() + self._max_wall_clock_sec
        first = self._try(url, output_path, with_cookies=True, within_sec=self._max_wall_clock_sec, refuse=refuse)
        without_cookies = first.status is DownloadStatus.BOT_DETECTED and self._cookie_config is not None
        if not without_cookies and first.status is not DownloadStatus.HTTP_ERROR:
            return first
        left = int(ends_at - time.monotonic()) - _SECOND_TRY_WAIT_SEC
        if left < _SECOND_TRY_LEAST_SEC:
            return first
        logger.info("ytdlp_second_try", url=url, refused=first.error_message, without_cookies=without_cookies)
        time.sleep(_SECOND_TRY_WAIT_SEC)
        again = output_path.parent / "again"
        again.mkdir()
        return self._try(
            url, again / output_path.name, with_cookies=not without_cookies, within_sec=left, refuse=refuse
        )

    def _try(
        self,
        url: str,
        output_path: Path,
        *,
        with_cookies: bool,
        within_sec: int,
        refuse: Callable[[str, float | None], str | None] | None = None,
    ) -> DownloadResult:
        """Run yt-dlp once, and say what came of it.

        Args:
            url: The address.
            output_path: The trailer's path in the work folder.
            with_cookies: Give yt-dlp the cookies, when some are configured.
            within_sec: The seconds it may take.
            refuse: What judges the video, as :meth:`download` takes it.

        Returns:
            The result: ``BOT_DETECTED`` when YouTube refuses the machine, ``HTTP_ERROR`` for an HTTP
            refusal of the data, ``NOT_A_TRAILER`` for a video of another shape or refused by *refuse*
            (nothing of it is downloaded), ``YTDLP_ERROR`` for the rest.
        """
        reasons: list[str] = []
        unjudged: list[Exception] = []

        def by_what_it_is(info: Mapping[str, Any], **_incomplete: object) -> str | None:
            """yt-dlp's own filter: a reason leaves the video undownloaded, without an error."""
            reason = _shape_refused(info)
            if reason is None and refuse is not None and (title := info.get("title")):
                try:
                    reason = refuse(title, info.get("duration"))
                except Exception as exc:  # noqa: BLE001 — raised again below: yt-dlp would tell it as its own
                    unjudged.append(exc)
                    reason = "it could not be judged"
            if reason is not None:
                reasons.append(reason)
            return reason

        opts = {**self._build_opts(output_path, with_cookies), "match_filter": by_what_it_is}
        try:
            self._attempt_download(url, output_path, opts, within_sec)
        except _WallClockTimeout:
            logger.warning("ytdlp_download_timeout", url=url, wall_clock_sec=within_sec)
            return DownloadResult(status=DownloadStatus.YTDLP_ERROR, error_message="wall-clock timeout")
        except Exception as exc:  # noqa: BLE001 — yt-dlp raises untyped errors
            if unjudged:
                raise unjudged[0] from exc
            message = str(exc)
            if is_machine_refusal(message):
                logger.warning("ytdlp_bot_detected", url=url, error=message, with_cookies=with_cookies)
                return DownloadResult(status=DownloadStatus.BOT_DETECTED, error_message=message)
            refused = "http error" in message.lower()
            logger.warning("ytdlp_download_error", url=url, error=message, error_type=type(exc).__name__)
            return DownloadResult(
                status=DownloadStatus.HTTP_ERROR if refused else DownloadStatus.YTDLP_ERROR, error_message=message
            )
        if unjudged:
            raise unjudged[0]
        if reasons:
            logger.info("ytdlp_not_a_trailer", url=url, reason=reasons[0])
            return DownloadResult(status=DownloadStatus.NOT_A_TRAILER, error_message=reasons[0])
        refused_output = self._verify_output(output_path)
        if refused_output is not None:
            return refused_output
        logger.info("ytdlp_download_success", url=url, output_path=str(output_path))
        return DownloadResult(status=DownloadStatus.SUCCESS, output_path=output_path)
