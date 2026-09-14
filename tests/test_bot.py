import pytest

from buysignal import __main__ as entrypoint


def test_handle_shutdown_signal_raises_keyboard_interrupt():
    with pytest.raises(KeyboardInterrupt):
        entrypoint._handle_shutdown_signal(None, None)
