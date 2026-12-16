"""The application's warnings and errors, with their traceback, on the container's standard error."""

import logging
import sys

_NAME = "diddi-console"


class _StandardErrorHandler(logging.StreamHandler):
    """Writes to whatever standard error is at that moment, not the one that existed when it was created."""

    def __init__(self) -> None:
        super().__init__()

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:
        pass


def configure_console_logging() -> None:
    """Without this, turning on the telemetry export gives `diddi_shop` a handler of its own: Python then never falls
    back to printing, and an unexpected error leaves nothing in `docker logs`. Safe to call many times."""
    logger = logging.getLogger("diddi_shop")
    if any(handler.get_name() == _NAME for handler in logger.handlers):
        return
    handler = _StandardErrorHandler()
    handler.set_name(_NAME)
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(handler)
