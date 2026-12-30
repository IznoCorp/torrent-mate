# Logging

How the engine writes what it does: one structured logger, two sinks, a redaction layer, the naming and `exc_info`
conventions, and the line between what a person reads and what a machine reads.

## One logger, three channels

| Channel | Use for | API | Lands in |
| --- | --- | --- | --- |
| **Structured log** | Everything a developer or an operator may grep or aggregate: errors, progress, decisions, side effects. | `log = get_logger("<module>")`, then `log.info("event_name", key=value)`. | The console (colour) and the JSON file. |
| **CLI output** | What a person reads in a command: headers, tables, summaries. | `state["console"].print(...)`, or `emit(...)` of `cli_helpers/output.py` when the command honours `--format`. | The terminal only. |
| **Interactive prompt** | Reading an answer. | `typer.prompt(...)`, `typer.confirm(...)`, and `typer.echo(...)` for plain text. | The terminal only. |

There is no `print()` and no stdlib `logging.getLogger` in production modules (`personalscraper/logger.py` alone configures
the standard library), and `structlog.get_logger` is not called directly: every module goes through
`personalscraper.logger.get_logger`. These are conventions held by review: the AST script that once checked them,
`scripts/check_logging.py`, was removed (`git show 2686d5e53^:scripts/check_logging.py` reads it).

```python
from personalscraper.logger import get_logger

log = get_logger("my_module")

# Event name: snake_case and stable. The context goes in keywords, never in the event string.
log.info("rsync_start", source=src, dest=dst)
log.warning("ffprobe_failed", path=str(path), error=str(exc))
log.exception("ingest_qbit_login_failed", host=host)
```

## The sinks

`configure_logging(verbose, quiet)` (`personalscraper/logger.py`), called by the CLI's top-level callback, sets up:

- a **console** handler, rendered in colour at `INFO` (`DEBUG` with `--verbose`, `WARNING` with `--quiet`, which `--verbose`
  overrides). When `PERSONALSCRAPER_TRIAL` is set (a worker's trial of a deleting command, whose output a person reads
  before the real run) the console keeps only errors and has no colour; the file keeps everything;
- a **JSON Lines file**, `logs/personalscraper.json` under the clone, always at `DEBUG`, rotated at midnight with 30 days of
  backups (`cleanup_old_logs` removes older files too). A deployed environment writes it under its own clone; PM2 also
  captures the console in its own logs (see [`operations.md`](operations.md)).

Standard-library records (`requests`, `urllib3`, `qbittorrentapi`, `httpx`) go through the same formatters: the third-party
loggers sit at `WARNING` (`qbittorrentapi` at `INFO`, for its session events), and `enzyme`, which logs a benign MKV
condition as an error, is silenced. Time stamps are ISO, local time.

## Redaction

A secret must never reach a log file. `redact_secrets` is a structlog processor on both sinks and on the standard-library
chain, with three layers, because each alone has a hole:

1. **By field name.** A key that looks like a secret (`api_key`, `token`, `password`, `passkey`, `authorization`,
   `cookie_file`, `credentials`, compound forms such as `plex_token`) has its value replaced wholesale by
   `***REDACTED***`. A counter such as `token_count` is not touched.
2. **By URL content.** Every string is scrubbed for a credential inside a URL: a secret query parameter (`apikey=`,
   `passkey=`, `token=`, also percent-encoded inside a magnet's tracker payload), the user and password of
   `scheme://user:pass@host`, and a push token in a request path. The parameter name stays, so the line says which secret
   was elided.
3. **By value.** At configuration time the values of every environment variable whose name looks like a secret are
   registered and replaced wherever they appear (the traceback of an exception included), whatever the surrounding text.
   A value under eight characters is not registered.

The traceback is redacted after it is rendered into a string, and the console's traceback shows no locals. A new secret
field name is covered by the first layer when it follows the usual words; a new shape of secret in a URL is added to the
regular expressions in `logger.py`.

## Event names

The event name is part of the observability contract: log queries, dashboards and the pins of `tests/test_event_names.py`
depend on it, so a rename is a breaking change.

- snake_case throughout; no camelCase, no hyphen.
- Prefixed by what emits it (`ingest_*`, `dispatch_*`, `scrape_*`, `circuit_*`, `verify_*`…); the application layer uses
  dotted prefixes (`app.follows.reproject_failed`, `indexer.scan.disk_done`).
- Past tense for a change of state (`_moved_ok`, `_login_failed`, `_opened`, `_started`, `_completed`); a noun phrase is
  fine for a recognised error state (`_lockout`).
- A domain event inside a step reads `<step>_<action>_<state>`: `verify_item_done` is the reference. An older short name
  (`moved`, `rsync_start`) is tolerated where it exists; a new event follows the template.

### Reserved keywords

These names carry the same meaning wherever they appear.

| Keyword | Type | Meaning |
| --- | --- | --- |
| `item` | `str` | A human-readable item name (folder name or title). |
| `item_id` | `int` | The item's primary key. |
| `disk_id` | `str` | A disk identifier as in `config/disks.json5`. |
| `status` | `str` | An outcome: `"valid"`, `"blocked"`, `"ok"`, `"failed"`. |
| `errors` | `list[str]` | Failure reasons; an empty list is a success. |
| `checks_passed`, `checks_total` | `int` | The verify counts. |
| `path` | `str` | A filesystem path, always `str(path)`. |
| `error` | `str` | `str(exc)`, alongside `exc_info`. |
| `exit_code` | `int` | A command's exit code. |

## `exc_info`

- **A.** `log.exception(...)` never takes `exc_info`: it is implicit.
- **B.** Any other level inside an `except` block attaches the traceback with `exc_info=True` and the message with
  `error=str(exc)`:

  ```python
  except OSError as exc:
      log.warning("disk_usage_failed", disk=disk.id, exc_info=True, error=str(exc))
  ```

- **C.** Inside an active `except` block `exc_info` is never an exception instance: always `True`.
- **D.** Outside an active `except` block (a tenacity `before_sleep` callback, a signal handler, a callback of a future)
  `exc_info=True` finds no exception, so the instance itself is passed: `exc_info=exc if exc is not None else False`.
  `build_retry_logger(log, "event_name")` in `personalscraper/core/http_helpers.py` is the canonical implementation.

## A service that is down

A service read in a loop fails the same way at every look while it is down. Its outage is not one failure per look: it goes
through `OUTAGES` (`personalscraper/core/outages.py`), shared by every reader of the process.

| Event | When | Keywords |
| --- | --- | --- |
| `service_outage_started` | the first read that fails | `service`, `cause`, `error` |
| `service_outage_lasts` | once an hour while it lasts, and at once when its cause changes | the same, `lasted_s`, `failed_reads` |
| `service_outage_ended` | the first read that succeeds | `service`, `lasted_s`, `failed_reads` |

All three are warnings, without a traceback; the looks in between write nothing. `cause` is `connection_refused`, `timeout`,
`unreachable`, or `http_401`, `http_403`, `http_502`, `http_503`, `http_504`. Anything else (another status, a fault of the
code) is no outage: `OUTAGES.silent` answers `False` and the reader logs it under its own event, traceback included, at every
look:

```python
except TORRENT_LISTING_ERRORS as exc:
    if not OUTAGES.silent(client_name(client), exc):
        log.warning("watcher_poll_error", exc_info=True, error=str(exc))
    return None
OUTAGES.answered(client_name(client))
```

`urllib3`'s own line on each connection it tries again is written under `--verbose` only.

## A broad `except Exception`

When catching `Exception` is unavoidable (a third-party adapter with an unpredictable hierarchy, a safety net that must keep
a run going, a subscriber that must not break its emitter), the line carries `# noqa: BLE001 — <why narrowing is not
feasible>`. The rule is on (`BLE` in the ruff selection) and applies to new and touched code.

## What a person reads and what a machine reads

A command that prints a summary to the console (`Verify: 3 valid, 1 blocked`) also logs it at the same place, because a
console-only summary is invisible to log aggregation:

```python
console.print(f"[bold]Verify:[/bold] {valid} valid, {blocked} blocked")
log.info("verify_summary", valid=valid, blocked=blocked)
```

`tests/integration/test_console_log_parity.py` enforces it: a command that prints a bold summary needs a `@cli_telemetry`
decorator or a `log.info` in its body.

### CLI telemetry

A command is registered with `command_with_telemetry("<name>")` (`personalscraper/cli_app.py`), which wraps it in
`@cli_telemetry` (`personalscraper/cli_telemetry.py`) and registers it with Typer. Three events per invocation:

| Event | When | Extra keywords |
| --- | --- | --- |
| `cli.invoke.<name>` | on entry | the command's keywords, `ctx` excluded |
| `cli.complete.<name>` | a clean return | `exit_code` |
| `cli.failed.<name>` | an unhandled exception | `error`, `error_type`; the exception is re-raised |

A `typer.Exit` is control flow, not a failure. The dotted key lets one prefix query select the CLI layer (`cli.*`),
distinct from the domain events. The decorator sits between the registration and `@handle_cli_errors`, so that
`cli.failed` fires before the error formatter swallows the exception. The `boundary()` decorator of
`cli_helpers/boundary.py` records the same shape; a context variable makes exactly one of the two layers record.

## Where the code is

- `personalscraper/logger.py`: the factory, `configure_logging`, `get_logger`, the redaction, `cleanup_old_logs`.
- `personalscraper/cli_telemetry.py`: the telemetry decorator and `run_with_telemetry`.
- `personalscraper/core/http_helpers.py`: `build_retry_logger`.
- `personalscraper/core/outages.py`: `OUTAGES`, the outages of the services read in a loop.
- `tests/test_event_names.py` pins the literal event names; `tests/integration/test_console_log_parity.py` the dual emission.
- The in-process events other components subscribe to are a different thing: [`event-bus.md`](event-bus.md).
