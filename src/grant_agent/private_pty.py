"""A terminal on a Mac: the program runs on a pseudo-terminal of its own, in a session of its own.

The same small interface as private_conpty.PrivateConPTY on Windows, for the terminal pane and the CLI helper.
"""
from __future__ import annotations

import codecs
import os
import select
import signal
import struct
import subprocess
import threading
import time

# The shell opens the terminal itself: the first program of a new session that opens one owns it, which is what makes
# Ctrl-C and job control work. So no code of this service has to run in the child between fork and exec.
OWN_TERMINAL = 'exec 0<>"$0" 1>&0 2>&0; exec "$@"'
STALLED_S = 10


def programs_hear_ctrl_c():
    """Started in the background, this service ignores Ctrl-C, and every program it starts would inherit that: Ctrl-C in a
    terminal would do nothing. A handler that does nothing keeps the service as it is and is not handed on."""
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGINT, signal.SIGQUIT):
            if signal.getsignal(number) == signal.SIG_IGN:
                signal.signal(number, lambda *_: None)


class PrivatePty:
    @classmethod
    def spawn(cls, argv, cwd=None, env=None, dimensions=(24, 80)):
        if os.environ.get("NEYVIA_PROOF_CREDENTIAL_GUARD") == "1":
            from .proof_credential_guard import check_process
            check_process(argv)
        programs_hear_ctrl_c()
        self = cls()
        self.closed = False
        self._lock, self._typing = threading.Lock(), threading.Lock()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        # The program's end stays open here too: macOS drops output nobody read yet when the last holder leaves.
        self._ours, self._theirs = os.openpty()
        try:
            os.set_blocking(self._ours, False)
            self.setwinsize(*dimensions)
            self._process = subprocess.Popen(["/bin/sh", "-c", OWN_TERMINAL, os.ttyname(self._theirs), *argv], cwd=cwd, env=env,
                                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, start_new_session=True)
        except BaseException:
            self.closed = True
            self._release()
            raise
        self.pid = self._process.pid
        return self

    def _release(self):
        os.close(self._ours)
        os.close(self._theirs)

    @property
    def exitstatus(self):
        return self._process.poll()

    def isalive(self):
        return not self.closed and self._process.poll() is None

    def read(self, size=4096):
        """The next output, waiting for it; EOFError once the program ended and everything it wrote was read."""
        while True:
            ended = self._process.poll() is not None
            news = select.poll()  # select() cannot count past 1024 open files
            news.register(self._ours, select.POLLIN)
            ready = news.poll(0 if ended else 250)
            with self._lock:
                if self.closed:
                    raise EOFError
                try:
                    data = os.read(self._ours, size) if ready else b""
                except BlockingIOError:
                    data = b""
            if data:
                text = self._decoder.decode(data)
                if text:
                    return text
            elif ended:
                with self._lock:
                    if not self.closed:
                        self.closed = True
                        self._release()
                raise EOFError

    def write(self, text):
        data, stalled = text.encode("utf-8", "replace"), time.monotonic() + STALLED_S
        with self._typing:
            while data:
                with self._lock:
                    if self.closed:
                        raise OSError("This terminal is closed")
                    try:
                        sent = os.write(self._ours, data[:1024])
                    except BlockingIOError:
                        sent = 0
                if sent:
                    data, stalled = data[sent:], time.monotonic() + STALLED_S
                elif time.monotonic() > stalled:
                    raise OSError("The program in this terminal does not take what is typed")
                else:
                    time.sleep(0.02)
        return len(text)

    def setwinsize(self, rows, cols):
        import fcntl
        import termios
        with self._lock:
            if not self.closed:
                fcntl.ioctl(self._ours, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def _signal(self, number, group):
        try:
            os.killpg(group, number)
            return True
        except (ProcessLookupError, PermissionError):  # macOS says "not permitted" once only an ended program is left
            return False

    def terminate(self, force=False):
        """Closes like a terminal window: the shell and what runs in front are told to end, and stopped if they do not.
        What the person sent to run on without a terminal (nohup) stays."""
        with self._lock:
            if self.closed:
                return True
            try:
                front = os.tcgetpgrp(self._ours)
            except OSError:
                front = 0
            self.closed = True
            self._release()
        left = {self.pid, *([front] if front > 1 else [])}
        left = {group for group in left if self._signal(signal.SIGHUP, group)}
        until = time.monotonic() + 2
        while left and time.monotonic() < until:
            time.sleep(0.05)
            self._process.poll()  # an ended shell that nobody collected would keep its group's number taken
            left = {group for group in left if self._signal(0, group)}
        for group in left:
            self._signal(signal.SIGKILL, group)
        try:
            self._process.wait(2)
        except subprocess.TimeoutExpired:
            pass
        return True

    close = terminate
