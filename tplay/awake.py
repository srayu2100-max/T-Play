"""Keep the music computer awake while T-Play plays (owner, 8 Dec 2026: "the internet sleep issue").

A computer that goes to sleep stops the music and drops the internet, and a laptop's power plan often does that after
15-30 minutes without a key press. While T-Play plays, it asks the system not to sleep (the screen may still turn off):
  Windows   SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED)
  macOS     caffeinate -i -w <T-Play's process>   (ends by itself when T-Play ends)
  Linux     systemd-inhibit --what=idle:sleep     (where systemd is there)
When the music stops, the computer may sleep again as usual.

During an emergency message (set(True, display=True)) the screen is kept on too:
  Windows   ES_DISPLAY_REQUIRED is added
  macOS     caffeinate -d -i -w <pid>
  Linux     systemd-inhibit as above, and refresh() runs "xdg-screensaver reset" every 30 s when that program exists
"""

import os
import shutil
import subprocess
import sys

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x00000001, 0x00000040
ES_DISPLAY_REQUIRED = 0x00000002


class KeepAwake:
    def __init__(self, platform=None, runner=None):
        self.platform = platform or sys.platform
        self.runner = runner or subprocess.Popen
        self.on = False
        self.display = False        # the screen is kept on too (an emergency message is shown)
        self.process = None
        self.last_error = ""        # why keeping awake did not work (written to the log once per reason)
        self.last_reset = 0.0

    def refresh(self, now=None):
        """Linux: while the screen must stay on, reset the screen saver every 30 seconds. Never raises."""
        if not (self.on and self.display) or self.platform in ("win32", "darwin"):
            return
        import time
        now = time.time() if now is None else now
        if now - self.last_reset < 30 or not shutil.which("xdg-screensaver"):
            return
        self.last_reset = now
        try:
            self.runner(["xdg-screensaver", "reset"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as error:
            self._fail(error)

    def _fail(self, error):
        reason = "%s: %s" % (type(error).__name__, error)
        if reason != self.last_error:
            self.last_error = reason
            from . import applog
            applog.write("Keep awake did not work: " + reason)

    def set(self, wanted, display=False):
        """Keep the computer awake (True) or let it sleep again (False); display=True also keeps the screen on.
        Never raises."""
        wanted = bool(wanted)
        display = bool(display) and wanted
        if wanted == self.on and display == self.display:
            return
        try:
            if self.platform == "win32":
                import ctypes
                flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED |
                                         (ES_DISPLAY_REQUIRED if display else 0) if wanted else 0)
                ctypes.windll.kernel32.SetThreadExecutionState(flags)
            elif wanted:
                if self.process is not None:          # the screen setting changed: start the holder again
                    self.process.terminate()
                    self.process = None
                command = None
                if self.platform == "darwin":
                    command = ["caffeinate"] + (["-d"] if display else []) + ["-i", "-w", str(os.getpid())]
                elif shutil.which("systemd-inhibit"):
                    # The block must end with T-Play, even if T-Play crashes or is killed: the held command
                    # ends when T-Play's process (our pid) is gone, and then the inhibitor ends with it.
                    if shutil.which("tail"):
                        holder = ["tail", "--pid=%d" % os.getpid(), "-f", "/dev/null"]
                    else:
                        holder = ["sh", "-c", "while kill -0 %d 2>/dev/null; do sleep 30; done" % os.getpid()]
                    command = ["systemd-inhibit", "--what=idle:sleep", "--who=T-Play", "--why=Playing music",
                               "--mode=block"] + holder
                if command:
                    self.process = self.runner(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif self.process is not None:
                self.process.terminate()
                self.process = None
            self.on = wanted
            self.display = display
            self.last_error = ""
        except Exception as error:
            self.process = None
            self.on = False
            self.display = False
            self._fail(error)
