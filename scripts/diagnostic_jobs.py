"""Bounded, explicit GPU diagnostics, invoked only via authenticated user request.

The HTTP client cannot choose commands or arguments. These are synthetic tests,
not inference, and running them competes with a loaded model for GPU resources.
"""
import os
import selectors
import signal
import subprocess
import threading
import tempfile
import time

TESTS = (
    ("Mamba-2 HIP (synthetic)", "/usr/local/bin/restrata-mamba2-hip-test"),
    ("Nemotron MoE HIP (synthetic)", "/usr/local/bin/restrata-nemotron-moe-hip-test"),
    ("Nemotron GGUF runner HIP (synthetic)", "/workspace/restrata-tests/dev/nemotron-fixture-run.py"),
)


class DiagnosticJobs:
    def __init__(self, tests=TESTS, timeout=300, log_limit=65536):
        self.tests = tuple(tests)
        self.timeout = timeout
        self.log_limit = log_limit
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.state = {"state": "idle", "log": "", "results": []}

    def snapshot(self):
        with self.lock:
            return {**self.state, "results": [dict(r) for r in self.state["results"]]}

    def _append(self, s):
        with self.lock:
            self.state["log"] = (self.state["log"] + s)[-self.log_limit:]

    def start(self):
        with self.lock:
            if self.state["state"] == "running":
                return False
            self.cancel.clear()
            self.state = {"state": "running", "log": "Синтетические GPU-тесты; это не запуск модели.\n", "results": []}
            threading.Thread(target=self._run, daemon=True).start()
            return True

    def stop(self):
        with self.lock:
            if self.state["state"] != "running":
                return False
            self.cancel.set()
            return True

    @staticmethod
    def _kill(proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def _run(self):
        try:
            for name, executable in self.tests:
                if self.cancel.is_set():
                    break
                self._append("\n[RUN] " + name + "\n")
                status = "ERROR"
                try:
                    # The worker owns this directory. It is removed even when
                    # cancellation kills the fixture generator mid-test.
                    with tempfile.TemporaryDirectory(prefix="restrata-gpu-job-") as tmp:
                        proc = subprocess.Popen([executable], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, start_new_session=True, bufsize=0,
                                                env={**os.environ, "TMPDIR": tmp})
                        try:
                            deadline = time.monotonic() + self.timeout
                            with selectors.DefaultSelector() as sel:
                                sel.register(proc.stdout, selectors.EVENT_READ)
                                while True:
                                    if self.cancel.is_set() or time.monotonic() >= deadline:
                                        status = "CANCELLED" if self.cancel.is_set() else "TIMEOUT"
                                        self._kill(proc)
                                        proc.wait()
                                        break
                                    events = sel.select(0.2)
                                    if events:
                                        chunk = os.read(proc.stdout.fileno(), 4096)
                                        if not chunk:
                                            status = "PASS" if proc.wait() == 0 else "FAIL"
                                            break
                                        self._append(chunk.decode("utf-8", errors="replace"))
                        finally:
                            if proc.poll() is None:
                                self._kill(proc)
                                proc.wait()
                            proc.stdout.close()
                except OSError as exc:
                    self._append("[ERROR] " + str(exc) + "\n")
                with self.lock:
                    self.state["results"].append({"name": name, "status": status})
                self._append("[" + status + "] " + name + "\n")
                if status == "CANCELLED":
                    break
            self._append("\n[SKIP] Реальная модель, logits и lifecycle: ещё не проверены.\n")
            with self.lock:
                self.state["state"] = "cancelled" if self.cancel.is_set() else "finished"
        except Exception as exc:
            self._append("\n[ERROR] diagnostic worker: " + str(exc) + "\n")
            with self.lock:
                self.state["state"] = "error"
