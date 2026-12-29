"""
Launcher for Crash Out Multi-Agent POC Application (Vidu-only).
"""
import os
import signal
import sys

import uvicorn

# Import app package early so the Windows Proactor connection-reset patch
# is installed before uvicorn opens sockets for /outputs video streaming.
import app.main  # noqa: F401


def _guard_windows_reload(timeout: float = 8.0) -> None:
    """Stop a worker that ignores the reload signal, so old code never keeps serving."""
    from uvicorn._subprocess import get_subprocess
    from uvicorn.supervisors import ChangeReload

    class GuardedReload(ChangeReload):
        def restart(self) -> None:
            if hasattr(self, "mtimes"):
                self.mtimes = {}
            self.is_restarting = True
            try:
                os.kill(self.process.pid, signal.CTRL_C_EVENT)
                sys.stdout.write(" ")
                sys.stdout.flush()
            except OSError:
                pass
            self.process.join(timeout)
            if self.process.is_alive():
                print(f"Worker did not stop within {timeout:.0f}s; forcing the reload.")
                self.process.kill()
                self.process.join()
            self.is_restarting = False
            self.process = get_subprocess(config=self.config, target=self.target, sockets=self.sockets)
            self.process.start()

    uvicorn.run.__globals__["ChangeReload"] = GuardedReload


if __name__ == "__main__":
    print("=" * 65)
    print("  CRASH OUT — Multi-Agent Animation Production Studio")
    print("  Video Engine: Vidu Q4 Preview (reference2video / img2video)")
    print("=" * 65)
    print("Starting server at http://127.0.0.1:8000 ...")
    # Mark reload mode so lifespan skips the in-process Temporal worker.
    # Otherwise Windows StatReload hangs on worker gRPC shutdown.
    os.environ["UVICORN_RELOAD"] = "1"
    os.environ["CRASHOUT_DEV_RELOAD"] = "1"
    if sys.platform == "win32":
        _guard_windows_reload()
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        timeout_graceful_shutdown=3,
        # Only watch app code — ignore outputs/docs/.env so reload stays stable.
        reload_dirs=["app"],
    )
