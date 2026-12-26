"""pytest fixtures and shared configuration."""

from __future__ import annotations

import copy
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

# ---------------------------------------------------------------------------
# Filesystem isolation — tests must never touch the user's real ~/.argos
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_argos_home(tmp_path, monkeypatch):
    """Redirect config + catalog cache to a per-test directory.

    Config.set() persists immediately, so any test that builds a page or the
    Shell would otherwise clobber the developer's real ~/.argos/config.json.
    """
    from argos.core import config as config_module
    from argos.core.catalog import aavso

    home = tmp_path / ".argos"
    monkeypatch.setattr(config_module, "_CONFIG_DIR", home)
    monkeypatch.setattr(config_module, "_CONFIG_FILE", home / "config.json")
    monkeypatch.setattr(aavso, "_CACHE_DIR", home / "cache" / "catalog")
    # S77: the Gaia DR3 cache too, and no Gaia request leaves a test (a re-run looks up
    # the proper motions of its VSX/VSP stars; a test that needs them passes its own).
    from argos.core.catalog import gaia

    monkeypatch.setattr(gaia, "_CACHE_DIR", home / "cache" / "gaia")

    def _no_gaia_network(*_args, **_kwargs):
        raise requests.ConnectionError("tests never reach the Gaia archive")

    monkeypatch.setattr(
        gaia,
        "requests",
        SimpleNamespace(post=_no_gaia_network, RequestException=requests.RequestException),
    )

    # S94: no time server is asked from a test (a test that needs one starts its own).
    from argos.server import clock_check

    monkeypatch.setattr(clock_check, "SERVERS", ())

    # Many tests build ``Config(dict(_DEFAULTS))``: a shallow copy, so a set()
    # during the test (connect_mount stores alpaca.host) writes into the
    # shared nested defaults and every later test sees it. Restore them.
    defaults = copy.deepcopy(config_module._DEFAULTS)
    yield
    config_module._DEFAULTS.clear()
    config_module._DEFAULTS.update(defaults)


# ---------------------------------------------------------------------------
# ASCOM Alpaca Simulator (localhost:32323) — for telescope/camera Alpaca tests
# ---------------------------------------------------------------------------

SIMULATOR_HOST = "localhost"
SIMULATOR_PORT = 32323


def is_simulator_running() -> bool:
    """Check if the ASCOM Alpaca Simulator is reachable."""
    try:
        requests.get(
            f"http://{SIMULATOR_HOST}:{SIMULATOR_PORT}/api/v1/telescope/0/connected",
            timeout=1,
        )
        return True
    except Exception:
        return False


simulator_required = pytest.mark.skipif(
    not is_simulator_running(),
    reason="ASCOM Alpaca Simulator not running on localhost:32323",
)


# ---------------------------------------------------------------------------
# Seestar native simulator (seestar_alp) — for native JSON-RPC client tests
# ---------------------------------------------------------------------------

#: Absolute path to the seestar_alp simulator source directory.
_SEESTAR_SIM_DIR = Path(__file__).parents[2] / "seestar_alp-main" / "simulator" / "src"

#: Ports used by the simulator during tests (different from real device ports).
_SIM_TCP_PORT = 14700
_SIM_UDP_PORT = 14720
_SIM_HOST = "127.0.0.1"


def _is_seestar_sim_available() -> bool:
    return (_SEESTAR_SIM_DIR / "main.py").exists()


def _wait_for_tcp(host: str, port: int, timeout: float = 8.0) -> bool:
    """Poll until the TCP port accepts connections or the timeout expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.15)
    return False


@pytest.fixture(scope="session")
def seestar_simulator():
    """Start the seestar_alp simulator in an in-process background thread.

    Yields a dict with ``host``, ``tcp_port``, and ``udp_port``.
    Automatically skipped if the seestar_alp checkout is not present next to
    this repository, or if its dependencies are not installed.

    The simulator's dependencies (tomlkit, pyhocon, blinker, pydash, geomag,
    tzlocal) are already in this project's ``dev`` extra, so ``uv sync --extra
    dev`` covers them; no separate pip install is needed.
    """
    if not _is_seestar_sim_available():
        pytest.skip(
            f"seestar_alp simulator not found at {_SEESTAR_SIM_DIR}. "
            "Clone https://github.com/smart-underworld/seestar_alp as the directory "
            "name 'seestar_alp-main', beside this repository, to run native tests."
        )

    # Add simulator source to sys.path so its local imports resolve.
    sim_dir_str = str(_SEESTAR_SIM_DIR)
    added_to_path = sim_dir_str not in sys.path
    if added_to_path:
        sys.path.insert(0, sim_dir_str)

    try:
        from config import Config as _SimConfig  # type: ignore[import]
        import log as _sim_log  # type: ignore[import]
        from listener import SocketListener  # type: ignore[import]
    except ModuleNotFoundError as exc:
        pytest.skip(
            f"Seestar simulator dependency missing: {exc}. "
            "Run: pip install tomlkit pyhocon blinker pydash geomag tzlocal"
        )
        return  # unreachable, satisfies type checker

    # Configure the simulator to use test ports so it doesn't collide with a
    # real device that might be on the network.
    _SimConfig.load_toml()
    _SimConfig.ip_address = _SIM_HOST
    _SimConfig.tcp_port = _SIM_TCP_PORT
    _SimConfig.udp_port = _SIM_UDP_PORT
    _SimConfig.log_to_stdout = False
    _SimConfig.log_heartbeat_msgs = False

    logger = _sim_log.init_logging()
    listener = SocketListener(logger, _SIM_HOST, _SIM_TCP_PORT, _SIM_UDP_PORT)
    shutdown = threading.Event()
    listener.shutdown_event = shutdown

    thread = threading.Thread(
        target=listener._start_socket_listener,
        name="seestar-sim",
        daemon=True,
    )
    thread.start()

    if not _wait_for_tcp(_SIM_HOST, _SIM_TCP_PORT, timeout=8.0):
        shutdown.set()
        thread.join(timeout=2.0)
        pytest.fail("Seestar simulator TCP port did not open within 8 s")

    yield {
        "host": _SIM_HOST,
        "tcp_port": _SIM_TCP_PORT,
        "udp_port": _SIM_UDP_PORT,
    }

    # Teardown: stop the listener thread gracefully.
    shutdown.set()
    thread.join(timeout=3.0)
    if added_to_path:
        sys.path.remove(sim_dir_str)
