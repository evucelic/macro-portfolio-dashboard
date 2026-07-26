import signal

import telegram_bot
from runner import refresh_macro, run_forever


def _handle_shutdown_signal(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _handle_shutdown_signal)

    telegram_bot.start()
    telegram_bot.notify_started()
    try:
        refresh_macro()
    except Exception as exc:
        print(f"startup refresh_macro failed ({type(exc).__name__}: {exc}); continuing.")
    try:
        run_forever(on_tick=telegram_bot.handle_tick)
    finally:
        telegram_bot.notify_stopped()
