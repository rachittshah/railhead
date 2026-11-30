"""Manage one headless OpenTTD dedicated-server process in an isolated instance directory.

Each instance gets its own ``openttd.cfg`` (``-c``), ``save/``, ``game/``, ``ai/`` and random
loopback ports, so many servers (e.g. world forks) can run side by side.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from railhead.admin_client import AdminClient
from railhead.engine import find_openttd, scripts_dir

# Settings every Railhead server needs (evidence: docs/research/03-openttd-source.md §2, §4, §6).
BASE_SETTINGS: dict[str, dict[str, str]] = {
    "network": {
        "allow_insecure_admin_login": "true",  # loopback only
        "server_advertise": "false",
        "frame_freq": "0",
        "commands_per_frame": "1024",
        "commands_per_frame_server": "1024",
        "min_active_clients": "0",
        "pause_on_join": "false",
        "max_lag_time": "65535",
        "server_name": "railhead",
    },
    "construction": {"command_pause_level": "3"},  # build while paused (deterministic lockstep)
    "script": {"script_max_opcode_till_suspend": "250000", "script_max_memory_megabytes": "1024"},
    "ai": {"ai_in_multiplayer": "true"},
    "gui": {"threaded_saves": "false", "autosave_interval": "0"},
    "difficulty": {"max_no_competitors": "0"},
}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class ServerConfig:
    seed: int = 1
    map_x_log2: int = 6
    map_y_log2: int = 6
    landscape: str = "temperate"
    starting_year: int = 1950
    game_script: str | None = "RailheadBridge"
    game_script_settings: dict[str, int] = field(default_factory=dict)
    savegame: Path | None = None
    settings: dict[str, dict[str, str]] = field(default_factory=dict)
    debug: str | None = "script=2"  # OpenTTD -d levels; script>=2 logs script errors

    def merged_settings(self) -> dict[str, dict[str, str]]:
        out = {k: dict(v) for k, v in BASE_SETTINGS.items()}
        out.setdefault("game_creation", {}).update(
            map_x=str(self.map_x_log2),
            map_y=str(self.map_y_log2),
            landscape=self.landscape,
            starting_year=str(self.starting_year),
        )
        for section, kv in self.settings.items():
            out.setdefault(section, {}).update({k: str(v) for k, v in kv.items()})
        return out


class OpenTTDServer:
    def __init__(
        self, workdir: Path, config: ServerConfig, binary: Path | None = None, ready_timeout: float = 60.0
    ) -> None:
        # absolute: the engine runs with cwd=workdir, so a relative -c path would point nowhere
        self.workdir = Path(workdir).resolve()
        self.config = config
        self.binary = Path(binary) if binary else find_openttd()
        self.ready_timeout = ready_timeout
        self.admin_password = secrets.token_hex(12)
        self.admin_port = 0
        self.game_port = 0
        self.proc: subprocess.Popen | None = None
        self._exited = threading.Event()
        self._ready_admin: AdminClient | None = None
        self.log_path = self.workdir / "server.log"

    # ------------------------------------------------------------------ files
    @property
    def save_dir(self) -> Path:
        return self.workdir / "save"

    def _write_files(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        for sub in ("save", "game", "ai", "baseset", "scenario", "newgrf"):
            (self.workdir / sub).mkdir(exist_ok=True)
        # Link Railhead's Squirrel scripts (bridge GS + idle AI) into this instance's search path.
        try:
            sdir: Path | None = scripts_dir()
        except FileNotFoundError:
            sdir = None
        for kind in ("game", "ai"):
            src_root = sdir / kind if sdir else None
            if src_root and src_root.is_dir():
                for item in src_root.iterdir():
                    dst = self.workdir / kind / item.name
                    if not dst.exists():
                        os.symlink(item.resolve(), dst)
        settings = self.config.merged_settings()
        settings["network"]["server_admin_port"] = str(self.admin_port)
        settings["network"]["server_port"] = str(self.game_port)
        settings["network"]["admin_password"] = self.admin_password
        lines: list[str] = []
        for section, kv in settings.items():
            lines.append(f"[{section}]")
            lines += [f"{k} = {v}" for k, v in kv.items()]
            lines.append("")
        lines.append("[game_scripts]")
        if self.config.game_script:
            params = ",".join(f"{k}={v}" for k, v in self.config.game_script_settings.items())
            lines.append(f"{self.config.game_script} = {params}")
        lines.append("")
        lines += ["[ai_players]", ""]
        (self.workdir / "openttd.cfg").write_text("\n".join(lines))

    # ------------------------------------------------------------------ process
    def command(self) -> list[str]:
        cmd = [
            str(self.binary), "-D", f"127.0.0.1:{self.game_port}", "-c", str(self.workdir / "openttd.cfg"),
            "-x", "-X", "-G", str(self.config.seed),
        ]
        if self.config.savegame:
            cmd += ["-g", str(Path(self.config.savegame).resolve())]
        if self.config.debug:
            cmd += ["-d", self.config.debug]
        return cmd

    START_ATTEMPTS = 3

    def start(self) -> OpenTTDServer:
        """Launch the engine. free_port() can race with other engines started at the same moment (parallel
        replays), so a start that never answers, or whose admin join is refused, is retried on fresh ports."""
        last: Exception | None = None
        for _ in range(self.START_ATTEMPTS):
            self.admin_port, self.game_port = free_port(), free_port()
            self._write_files()
            self._launch()
            try:
                self._wait_ready()
                self._confirm_admin()
                return self
            except (TimeoutError, ConnectionError, OSError) as e:
                last = e
                self.stop()
        raise RuntimeError(f"openttd did not start after {self.START_ATTEMPTS} attempts: {last}")

    def _launch(self) -> None:
        with open(self.log_path, "ab") as log:  # the child keeps its own copy of the descriptor
            self.proc = subprocess.Popen(
                self.command(), cwd=self.workdir, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        # Popen.wait(timeout) polls on POSIX. One blocking waiter lets readiness and
        # shutdown wake as soon as the child is reaped, without quantizing close latency.
        proc = self.proc
        exited = self._exited = threading.Event()

        def reap() -> None:
            proc.wait()
            exited.set()  # capture this attempt's event, never a later launch's

        threading.Thread(target=reap, name="openttd-wait", daemon=True).start()

    def _confirm_admin(self) -> None:
        """Keep the survival window, then authenticate again to detect port takeover.

        A successful join alone cannot rule out an engine that exits just afterwards.
        There is no protocol message promising survival through this interval.
        """
        if self._exited.wait(0.3):
            raise ConnectionError(f"openttd exited right after start; log:\n{self.tail_log()}")
        self._check_running()
        client = AdminClient.connect("127.0.0.1", self.admin_port, self.admin_password, timeout=5.0)
        try:
            self._check_running()
        except BaseException:
            client.close()
            raise
        self._ready_admin = client

    def _check_running(self) -> None:
        if not self.running:
            code = self.proc.returncode if self.proc else None
            raise ConnectionError(f"openttd exited with {code}; see {self.log_path}:\n{self.tail_log()}")

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.ready_timeout
        last_err: Exception | None = None
        delay = 0.005
        while (remaining := deadline - time.monotonic()) > 0:
            self._check_running()
            try:
                with AdminClient.connect("127.0.0.1", self.admin_port, self.admin_password,
                                         timeout=min(5.0, remaining)):
                    pass
            except (OSError, TimeoutError, ConnectionError) as e:
                last_err = e
                self._check_running()
                if self._exited.wait(min(delay, max(0.0, deadline - time.monotonic()))):
                    raise ConnectionError(f"openttd exited during start; log:\n{self.tail_log()}") from e
                delay = min(delay * 2, 0.02)
            else:
                self._check_running()
                return
        raise TimeoutError(f"openttd not ready after {self.ready_timeout}s ({last_err}); log:\n{self.tail_log()}")

    def tail_log(self, n: int = 40) -> str:
        try:
            return "\n".join(self.log_path.read_text(errors="replace").splitlines()[-n:])
        except FileNotFoundError:
            return ""

    def stop(self, timeout: float = 5.0) -> None:
        client, self._ready_admin = self._ready_admin, None
        try:
            if client is not None:
                client.close()
        finally:
            self._stop_process(timeout)

    def _stop_process(self, timeout: float) -> None:
        if not self.proc:
            return
        try:
            if self.proc.poll() is not None:
                return
            try:
                if self.proc.stdin:
                    self.proc.stdin.write(b"quit\n")
                    self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            if not self._exited.wait(timeout):
                self.proc.kill()
                if not self._exited.wait(5):
                    raise subprocess.TimeoutExpired(self.proc.args, 5)
        finally:
            if self.proc.stdin:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def admin(self, **kw) -> AdminClient:
        """Transfer the confirmed connection once, or open a new one for custom options."""
        client, self._ready_admin = self._ready_admin, None
        if client is not None:
            if not kw and client.alive:
                return client
            client.close()
        return AdminClient.connect("127.0.0.1", self.admin_port, self.admin_password, **kw)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def remove(self) -> None:
        self.stop()
        shutil.rmtree(self.workdir, ignore_errors=True)
