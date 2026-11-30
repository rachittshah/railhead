"""Engine start survives a port race: retry on fresh ports, and only return once our own admin port answers."""

from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from railhead import server as srv
from railhead.bridge import Bridge
from railhead.world import World


class _FakeProc:
    def poll(self):
        return None


def _server(tmp_path, monkeypatch, outcomes):
    s = srv.OpenTTDServer(tmp_path, srv.ServerConfig(), binary=Path("/bin/true"), ready_timeout=1.0)
    ports = iter(range(41000, 41100))
    monkeypatch.setattr(srv, "free_port", lambda: next(ports))
    monkeypatch.setattr(s, "_write_files", lambda: None)
    monkeypatch.setattr(s, "_launch", lambda: setattr(s, "proc", _FakeProc()))
    monkeypatch.setattr(s, "stop", lambda timeout=5.0: None)
    calls = iter(outcomes)

    def check():
        r = next(calls)
        if isinstance(r, Exception):
            raise r

    monkeypatch.setattr(s, "_wait_ready", check)
    monkeypatch.setattr(s, "_confirm_admin", lambda: None)
    return s


def test_start_retries_on_fresh_ports_after_a_refused_admin_join(tmp_path, monkeypatch):
    s = _server(tmp_path, monkeypatch, [ConnectionError("admin join refused"), None])
    s.start()
    assert (s.admin_port, s.game_port) == (41002, 41003)  # the second attempt, on new ports


def test_start_gives_up_after_three_attempts(tmp_path, monkeypatch):
    s = _server(tmp_path, monkeypatch, [TimeoutError("not ready")] * 3)
    with pytest.raises(RuntimeError, match="3 attempts"):
        s.start()


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []
        self.waits = []
        self.exit_at = None

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.exit_at is not None and self.exit_at <= self.now + seconds:
            self.now = max(self.now, self.exit_at)
            return True
        self.now += seconds
        return False


@pytest.fixture
def clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(srv.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(srv.time, "sleep", clock.sleep)
    return clock


def _live_server(tmp_path, clock):
    s = srv.OpenTTDServer(tmp_path, srv.ServerConfig(), binary=Path("openttd"), ready_timeout=1.0)
    s.proc = Mock(returncode=None)
    s.proc.poll.return_value = None
    s._exited = clock
    return s


def _admin(monkeypatch, *outcomes):
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    connect = Mock(side_effect=[*outcomes, client])
    monkeypatch.setattr(srv.AdminClient, "connect", connect)
    return connect


def test_ready_uses_short_bounded_backoff_then_authenticated_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    connect = _admin(monkeypatch, ConnectionRefusedError(), ConnectionRefusedError())
    s._wait_ready()
    assert clock.waits == pytest.approx([0.005, 0.01])
    assert not clock.sleeps
    assert connect.call_args.args == ("127.0.0.1", s.admin_port, s.admin_password)
    assert all(0 < c.kwargs["timeout"] <= 1.0 for c in connect.call_args_list)


def test_ready_does_not_wait_when_authenticated_engine_is_ready(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    _admin(monkeypatch)
    s._wait_ready()
    assert clock.waits == clock.sleeps == []


@pytest.mark.parametrize("error", [ConnectionRefusedError(), ConnectionError("wrong password")])
def test_ready_never_accepts_an_unavailable_or_wrong_engine(tmp_path, monkeypatch, clock, error):
    s = _live_server(tmp_path, clock)
    s.ready_timeout = 0.04
    monkeypatch.setattr(srv.AdminClient, "connect", Mock(side_effect=error))
    with pytest.raises(TimeoutError, match="not ready"):
        s._wait_ready()
    assert clock.now == pytest.approx(s.ready_timeout)
    assert max(clock.waits) <= 0.05


def test_ready_exit_is_retryable_and_detected_without_another_connect(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    clock.exit_at = 0.002
    connect = Mock(side_effect=ConnectionRefusedError())
    monkeypatch.setattr(srv.AdminClient, "connect", connect)
    with pytest.raises(ConnectionError, match="exited"):
        s._wait_ready()
    assert clock.now == 0.002
    assert connect.call_count == 1


def test_ready_polling_latency_stays_below_twenty_milliseconds(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    s.ready_timeout = 0.2
    monkeypatch.setattr(srv.AdminClient, "connect", Mock(side_effect=ConnectionRefusedError()))
    with pytest.raises(TimeoutError):
        s._wait_ready()
    assert max(clock.waits) <= 0.02


def test_ready_checks_child_liveness_after_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    s.proc.poll.side_effect = [None, 1]
    _admin(monkeypatch)
    with pytest.raises(ConnectionError, match="exited"):
        s._wait_ready()


def test_confirm_preserves_survival_interval_and_second_authenticated_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    connect = _admin(monkeypatch)
    s._confirm_admin()
    assert clock.now == pytest.approx(0.3)
    assert clock.waits == [0.3]
    assert not clock.sleeps
    assert connect.call_args.args == ("127.0.0.1", s.admin_port, s.admin_password)


def test_confirm_rejects_delayed_exit_without_waiting_out_settle(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    clock.exit_at = 0.2
    connect = _admin(monkeypatch)
    with pytest.raises(ConnectionError, match="exited"):
        s._confirm_admin()
    assert clock.now == 0.2
    connect.assert_not_called()


def test_confirm_rejects_port_taken_over_after_first_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    _admin(monkeypatch, ConnectionError("wrong password"))
    with pytest.raises(ConnectionError, match="wrong password"):
        s._confirm_admin()


def test_confirm_checks_child_again_after_second_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    s.proc.poll.side_effect = [None, 1]
    _admin(monkeypatch)
    with pytest.raises(ConnectionError, match="exited"):
        s._confirm_admin()


def test_world_uses_confirmed_connection_without_a_third_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    connect = _admin(monkeypatch)
    s._confirm_admin()
    client = s._ready_admin
    client.rcon.return_value = ["Game speed: 0"]
    monkeypatch.setattr(Bridge, "wait_ready", Mock(return_value={"v": 1}))
    w = World(s)
    assert w.admin is client
    assert s._ready_admin is None
    assert connect.call_count == 1
    client.close.assert_not_called()


@pytest.mark.parametrize("custom_options", [False, True])
def test_admin_opens_fresh_connection_if_cached_one_is_dead_or_options_change(
    tmp_path, monkeypatch, clock, custom_options,
):
    s = _live_server(tmp_path, clock)
    cached = Mock(alive=custom_options)
    s._ready_admin = cached
    connect = _admin(monkeypatch)
    options = {"name": "observer", "timeout": 2.0} if custom_options else {}
    client = s.admin(**options)
    assert client is not cached
    cached.close.assert_called_once_with()
    assert s._ready_admin is None
    connect.assert_called_once_with("127.0.0.1", s.admin_port, s.admin_password, **options)


def test_admin_transfers_confirmed_connection_only_once(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    cached = Mock(alive=True)
    s._ready_admin = cached
    connect = _admin(monkeypatch)
    assert s.admin() is cached
    assert s.admin() is not cached
    assert connect.call_count == 1


def test_stop_closes_unclaimed_confirmation_connection_even_after_child_exits(tmp_path, clock):
    s = _live_server(tmp_path, clock)
    s.proc.poll.return_value = 0
    cached = s._ready_admin = Mock()
    s.stop()
    cached.close.assert_called_once_with()
    assert s._ready_admin is None


def test_confirmation_closes_connection_if_child_dies_during_join(tmp_path, monkeypatch, clock):
    s = _live_server(tmp_path, clock)
    s.proc.poll.side_effect = [None, 1]
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(side_effect=lambda *exc: client.close() and False)
    monkeypatch.setattr(srv.AdminClient, "connect", Mock(return_value=client))
    with pytest.raises(ConnectionError, match="exited"):
        s._confirm_admin()
    client.close.assert_called_once_with()
    assert s._ready_admin is None


def test_start_retries_confirmation_failure_and_stops_each_failed_attempt(tmp_path, monkeypatch):
    s = _server(tmp_path, monkeypatch, [None, None, None])
    stop = Mock()
    monkeypatch.setattr(s, "stop", stop)
    monkeypatch.setattr(s, "_confirm_admin", Mock(side_effect=[ConnectionError("exited")] * 3))
    with pytest.raises(RuntimeError, match="3 attempts"):
        s.start()
    assert stop.call_count == 3
    assert (s.admin_port, s.game_port) == (41004, 41005)


def test_launch_reaps_its_own_process_without_timed_polling(tmp_path, monkeypatch):
    s = srv.OpenTTDServer(tmp_path, srv.ServerConfig(), binary=Path("openttd"))
    entered, release = Event(), Event()
    proc = Mock()

    def wait():
        entered.set()
        assert release.wait(2)
        return 0

    proc.wait.side_effect = wait
    monkeypatch.setattr(srv.subprocess, "Popen", Mock(return_value=proc))
    s._launch()
    try:
        assert entered.wait(1)
        assert not s._exited.is_set()
    finally:
        release.set()
    assert s._exited.wait(1)
    proc.wait.assert_called_once_with()


@pytest.mark.parametrize("exited", [False, True])
def test_stop_waits_for_exit_and_closes_stdin(tmp_path, clock, exited):
    s = _live_server(tmp_path, clock)
    s.proc.poll.return_value = 0 if exited else None
    s._exited = Mock()
    s._exited.wait.return_value = True
    s.stop()
    if not exited:
        s.proc.stdin.write.assert_called_once_with(b"quit\n")
        s.proc.stdin.flush.assert_called_once_with()
        s._exited.wait.assert_called_once_with(5.0)
    s.proc.kill.assert_not_called()
    s.proc.wait.assert_not_called()
    s.proc.stdin.close.assert_called_once_with()


def test_stop_kills_and_waits_for_reaping_if_graceful_quit_times_out(tmp_path, clock):
    s = _live_server(tmp_path, clock)
    s._exited = Mock()
    s._exited.wait.side_effect = [False, True]
    s.proc.stdin.write.side_effect = BrokenPipeError()
    s.stop(timeout=0.1)
    assert [c.args for c in s._exited.wait.call_args_list] == [(0.1,), (5,)]
    s.proc.kill.assert_called_once_with()
    s.proc.stdin.close.assert_called_once_with()


def test_stop_reports_a_process_that_does_not_exit_even_after_kill(tmp_path, clock):
    s = _live_server(tmp_path, clock)
    s._exited = Mock()
    s._exited.wait.return_value = False
    with pytest.raises(srv.subprocess.TimeoutExpired):
        s.stop(timeout=0.1)


def test_world_close_still_stops_engine_if_admin_close_fails():
    w = World.__new__(World)
    w.admin, w.server = Mock(), Mock()
    w.admin.close.side_effect = OSError("disconnected")
    with pytest.raises(OSError):
        w.close()
    w.server.stop.assert_called_once_with()


def test_hello_retries_dropped_requests_with_backoff_and_accepts_slow_reply(clock):
    bridge = Bridge(Mock())
    timeouts = []
    hello = {"v": 1, "loaded": True}

    def call(method, timeout):
        assert method == "hello"
        timeouts.append(timeout)
        # The VM drops the first request; later responses need 150 ms.
        if len(timeouts) == 1 or timeout < 0.15:
            clock.now += timeout
            raise TimeoutError()
        clock.now += 0.15
        return hello

    bridge.call = call
    assert bridge.wait_ready(timeout=2) == hello
    assert bridge.hello == hello
    assert timeouts == pytest.approx([0.05, 0.1, 0.2])


def test_hello_retry_respects_deadline_and_retains_long_reply_budget(clock):
    bridge = Bridge(Mock())
    timeouts = []

    def call(method, timeout):
        timeouts.append(timeout)
        clock.now += timeout
        raise TimeoutError()

    bridge.call = call
    with pytest.raises(TimeoutError, match="did not answer hello"):
        bridge.wait_ready(timeout=3.01)
    assert clock.now == pytest.approx(3.01)
    assert max(timeouts) == 1.0
    assert timeouts[0] == 0.05


def test_hello_does_not_retry_a_closed_admin_connection():
    bridge = Bridge(Mock())
    bridge.call = Mock(side_effect=ConnectionError("closed"))
    with pytest.raises(ConnectionError, match="closed"):
        bridge.wait_ready()
    assert bridge.call.call_count == 1


def test_company_polling_backs_off_until_a_new_company_is_visible(clock):
    w = World.__new__(World)
    w.admin = Mock()
    w.call = Mock(side_effect=[[{"id": 0}], [{"id": 0}], [{"id": 0}], [{"id": 0}, {"id": 1}], None])
    assert w._found_company() == 1
    assert clock.sleeps == pytest.approx([0.001, 0.002])
    w.call.assert_called_with("bind_company", company=1)


def test_company_polling_stops_at_deadline_without_binding(clock):
    w = World.__new__(World)
    w.admin = Mock()
    w.call = Mock(return_value=[])
    with pytest.raises(TimeoutError, match="company was not founded"):
        w._found_company(timeout=0.013)
    assert clock.now == pytest.approx(0.013)
    assert all(c.args == ("companies",) for c in w.call.call_args_list)
