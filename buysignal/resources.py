from contextlib import contextmanager
from contextvars import ContextVar
import threading

HEAVY_WORK_LOCK = threading.RLock()
FORCE_REFRESH = ContextVar("buysignal_force_refresh", default=False)


@contextmanager
def force_refreshes():
    token = FORCE_REFRESH.set(True)
    try:
        yield
    finally:
        FORCE_REFRESH.reset(token)
