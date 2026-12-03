# SPDX-License-Identifier: Apache-2.0
"""Run the standard CLI in its own hidden Windows console.

The launcher's pipe is its ownership handle. Closing the pipe (including on GUI
exit) sends Ctrl+C only to this console, giving each service its usual cleanup.
"""

import ctypes
import os
import signal
import sys
import threading

from guardian_tales.__main__ import main


def stop_on_disconnect():
    sys.stdin.buffer.read(1)
    if os.name == "nt":
        ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
    else:
        os.kill(os.getpid(), signal.SIGINT)


def run():
    args = sys.argv[1:]
    if args[0] in ("serve", "assets"):
        args.append("--restart-worker")
    threading.Thread(target=stop_on_disconnect, daemon=True).start()
    try:
        while True:
            try:
                main(args)
                return
            except SystemExit as exc:
                if exc.code != 75:
                    raise
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    run()
