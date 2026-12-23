"""Process-wide shared objects of the API: limiters, synthesis slots, caches.

Routes read them as ``state.NAME`` (never ``from .state import NAME``), so there
is exactly one of each and tests can replace one.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from .cache import AudioCache
from .config import SETTINGS
from .library import Library
from .projects import ProjectStore
from .rate_limit import RATE_LIMITER, SYNTHESIS_QUEUE, URDU_QUEUE, RateLimiter, SynthesisQueue
from .voices import is_urdu

# Rate limiter + synthesis queue are shared singletons (api/rate_limit.py)
# so the HTTP endpoint and the telephony WebSocket (api/telephony_stream.py)
# count against the same 60 req/min per key and the same 1-at-a-time
# synthesis slot. Two instances would silently double both limits.
rate_limiter = RATE_LIMITER
# Coarse per-IP limiter, applied BEFORE auth (m5): unauthenticated
# requests must not be able to flood the 401 path for free.
ip_limiter = RateLimiter(per_min=120)
synthesis_queue = SYNTHESIS_QUEUE  # English
urdu_queue = URDU_QUEUE  # Urdu: its own slot (audit P1-7)


def queue_for(voice_id: str) -> SynthesisQueue:
    return urdu_queue if is_urdu(voice_id) else synthesis_queue


# Identical-request audio cache (in-memory, per process); see api/cache.py.
AUDIO_CACHE = AudioCache(ttl_s=SETTINGS.cache_ttl_s, max_entries=SETTINGS.cache_max_entries)
# Generated-audio library (api/library.py) + which library item each cached
# result came from, so a cache hit can still be rated in the UI.
LIBRARY = Library(Path(SETTINGS.library_dir), SETTINGS.library_max_mb, SETTINGS.library_max_items)
# Long scripts, paragraph by paragraph (Studio page).
PROJECTS = ProjectStore(Path(SETTINGS.library_dir))
LIBRARY_IDS: OrderedDict[str, str] = OrderedDict()
