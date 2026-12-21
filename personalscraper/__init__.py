"""PersonalScraper — Media pipeline automation.

Automates the full media workflow: ingest from qBittorrent, sort by type,
scrape metadata from TMDB/TVDB, verify quality, and dispatch to storage disks.
"""

import time as _time

from dotenv import load_dotenv as _load_dotenv

#: Epoch at which this process first imported the package: the nearest reading to the process
#: start available without psutil, taken before the ~0.7 s of imports that follow (``personalscraper.cron_align``
#: needs it to tell a cron app PM2 started early from one the imports merely delayed).
PROCESS_START_EPOCH = _time.time()

# Load .env into os.environ at package import time so any subsequent module
# that reads credentials (api/_activation.py, api/torrent/_factory.py, etc.)
# sees them. Without this, the CLI starts without .env and every provider
# activation fails with "Missing required credentials". The legacy Settings
# class auto-loaded .env via pydantic-settings; the api-unify code path reads
# os.environ directly and so requires explicit bootstrap here.
_load_dotenv()

__version__ = "0.98.136.34"
