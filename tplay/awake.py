"""Keep the music computer awake while T-Play plays (owner, 8 Dec 2026: "the internet sleep issue").

A computer that goes to sleep stops the music and drops the internet, and a laptop's power plan often does that after
15-30 minutes without a key press. While T-Play plays, it asks the system not to sleep (the screen may still turn off):
  Windows   SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED)
  macOS     caffeinate -i -w <T-Play's process>   (ends by itself when T-Play ends)
  Linux     systemd-inhibit --what=idle:sleep     (where systemd is there)
When the music stops, the computer may sleep again as usual.
"""

import os
import shutil
import subprocess
import sys

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x00000001, 0x00000040


class KeepAwake:
    def __init__(self, platform=None, runner=None):
        self.platform = platform or sys.platform
        self.runner = runner or subprocess.Popen
        self.on = False
        self.process = None
        self.last_error = ""        # why keeping awake did not work (written to the log once per reason)

    def set(self, wanted):
        """Keep the computer awake (True) or let it sleep again (False). Never raises."""
        wanted = bool(wanted)
        if wanted == self.on:
            return
        try:
            if self.platform == "win32":
                import ctypes
                flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED if wanted else 0)
                ctypes.windll.kernel32.SetThreadExecutionState(flags)
            elif wanted:
                command = None
                if self.platform == "darwin":
                    command = ["caffeinate", "-i", "-w", str(os.getpid())]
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
            self.last_error = ""
        except Exception as error:
            self.process = None
            self.on = False
            reason = "%s: %s" % (type(error).__name__, error)
            if reason != self.last_error:
                self.last_error = reason
                from . import applog
                applog.write("Keep awake did not work: " + reason)
