"""Shared pytest setup: the suite runs offline and never spends.

An autouse fixture:
- unsets OPENAI_API_KEY / TELEGRAM_BOT_TOKEN / POSTIZ_API_KEY;
- points HTTP(S)_PROXY at a dead local port so child processes cannot reach
  the network either;
- makes socket connects, urllib.request.urlopen and `curl` subprocesses raise.

Tests that exercise HTTP code mock the module-level `urlopen` they import
(e.g. `openai_images.urlopen`), which bypasses the guard on purpose.
"""

from __future__ import annotations

import socket
import subprocess
import urllib.request

import pytest


class NetworkBlocked(RuntimeError):
    pass


def _blocked(*_args, **_kwargs):
    raise NetworkBlocked("network access is blocked in tests; mock it")


def _argv0(args, kwargs) -> str:
    cmd = args[0] if args else kwargs.get("args")
    if isinstance(cmd, (list, tuple)) and cmd:
        return str(cmd[0])
    if isinstance(cmd, str):
        return cmd.split()[0] if cmd.split() else ""
    return ""


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    for var in ("OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN", "POSTIZ_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    # Never read or write the operator's real global config.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    real_connect = socket.socket.connect

    def guarded_connect(self, address):
        if self.family == getattr(socket, "AF_UNIX", None):
            return real_connect(self, address)
        _blocked()

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(urllib.request, "urlopen", _blocked)

    real_run = subprocess.run
    real_popen = subprocess.Popen

    def guarded_run(*args, **kwargs):
        if _argv0(args, kwargs).rsplit("/", 1)[-1] == "curl":
            _blocked()
        return real_run(*args, **kwargs)

    class GuardedPopen(real_popen):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs):
            if _argv0(args, kwargs).rsplit("/", 1)[-1] == "curl":
                _blocked()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", guarded_run)
    monkeypatch.setattr(subprocess, "Popen", GuardedPopen)
    yield
