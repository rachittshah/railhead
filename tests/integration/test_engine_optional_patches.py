"""Behaviour that the optional engine patches (engine/optional/*.patch) must not change.

These tests run on whatever engine ``RAILHEAD_OPENTTD`` selects. The expected values were recorded from the
default engine, so the tests pass on it by construction; an engine built with the optional patches has to
give the same results.

``0005-script-sleep-without-exception.patch`` changes how ``Sleep`` suspends a script: through the Squirrel
VM's suspend flag where the default engine throws a C++ exception. The probe scripts below call ``Sleep``
from every kind of call site and the tests compare what each script did, tick by tick, whether it died, and
whether the engine stayed alive. ``0006-skip-frame-rate-clocks.patch`` stops the frame rate measurements at
unlimited speed; the ``fps`` console command must still give sane numbers when the speed changes.
"""

import re
import time

import pytest

from railhead.bridge import Bridge
from railhead.server import OpenTTDServer, ServerConfig

pytestmark = pytest.mark.integration

INFO = """class {name}Info extends {api}Info {{
	function GetAuthor()        {{ return "Railhead"; }}
	function GetName()          {{ return "{name}"; }}
	function GetDescription()   {{ return "Probe for the script Sleep tests."; }}
	function GetVersion()       {{ return 1; }}
	function MinVersionToLoad() {{ return 1; }}
	function GetDate()          {{ return "2026-11-30"; }}
	function CreateInstance()   {{ return "{name}"; }}
	function GetShortName()     {{ return "{short}"; }}
	function GetAPIVersion()    {{ return "15"; }}
	function GetURL()           {{ return ""; }}
	function GetSettings()      {{}}
{extra}}}
Register{api}({name}Info());
"""

MAIN = """class {name} extends {api}Controller {{
	function Mark(label) {{ {api}Log.Info("PROBE " + label + " " + {api}Controller.GetTick()); }}
{functions}
	function Start() {{
{body}
		this.Mark("END");
		while (true) {{ {api}Controller.Sleep(1000); }}
	}}
}}
"""

DIED = "The script died unexpectedly"


def run_probe(tmp_path, monkeypatch, body: str, functions: str = "", api: str = "GS", settings: dict | None = None,
              timeout: float = 40.0) -> dict:
    """Run one probe script on a new game until it marks END or dies. Returns its marks as (label, script
    tick), whether the script died, the error text it died with, and whether the engine still answers."""
    name = "SleepProbe" if api == "GS" else "SleepProbeAI"
    kind = "game" if api == "GS" else "ai"
    sdir = tmp_path / "scripts" / kind / name
    sdir.mkdir(parents=True)
    (tmp_path / "scripts" / ("ai" if kind == "game" else "game")).mkdir()
    extra = "" if api == "GS" else "\tfunction UseAsRandomAI()    { return false; }\n"
    (sdir / "info.nut").write_text(INFO.format(name=name, api=api, short="RHSP" if api == "GS" else "RHSA",
                                               extra=extra))
    (sdir / "main.nut").write_text(MAIN.format(name=name, api=api, functions=functions, body=body))
    monkeypatch.setenv("RAILHEAD_SCRIPTS", str(tmp_path / "scripts"))
    cfg = ServerConfig(seed=11, game_script=name if api == "GS" else None, debug="script=4",
                       settings=settings or {})
    with OpenTTDServer(tmp_path / "inst", cfg) as srv, srv.admin() as admin:
        if api == "AI":
            admin.rcon(f"start_ai {name}")
        deadline = time.monotonic() + timeout
        log = ""
        while time.monotonic() < deadline:
            log = srv.log_path.read_text(errors="replace")
            if "PROBE END" in log or DIED in log:
                break
            time.sleep(0.1)
        time.sleep(0.5)  # about 18 more ticks: a bad resume would show now
        alive = srv.running and admin.rcon("gamespeed") != []
        log = srv.log_path.read_text(errors="replace")
    errors = re.findall(r"Your script made an error: (.*)", log)
    return {"marks": [(m[0], int(m[1])) for m in re.findall(r"PROBE (\S+) (\d+)", log)],
            "died": DIED in log, "errors": errors, "alive": alive}


def test_sleep_in_the_main_loop(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		this.Mark("a");
		GSController.Sleep(3);
		this.Mark("b");
		GSController.Sleep(1);
		this.Mark("c");""")
    assert out == EXPECTED["main_loop"]


def test_sleep_from_a_nested_function(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		this.Mark("a");
		this.Nap(2);
		this.Mark("b");
		this.Nap(1);
		this.Mark("c");""", functions="""
	function Nap(n) { GSController.Sleep(n); this.Mark("in"); }""")
    assert out == EXPECTED["nested"]


def test_sleep_inside_try_catch(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		try {
			this.Mark("a");
			GSController.Sleep(2);
			this.Mark("b");
			throw "x";
		} catch (e) {
			this.Mark("caught");
			GSController.Sleep(1);
			this.Mark("c");
		}""")
    assert out == EXPECTED["try_catch"]


def test_sleep_from_a_generator(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		local g = this.Gen();
		local a = resume g;
		this.Mark("r" + a);
		local b = resume g;
		this.Mark("r" + b);""", functions="""
	function Gen() { this.Mark("g1"); yield 1; GSController.Sleep(2); this.Mark("g2"); yield 2; }""")
    assert out == EXPECTED["generator"]


def test_sleep_when_the_opcode_budget_runs_out(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		for (local round = 0; round < 6; round++) {
			local x = 0;
			for (local i = 0; i < 150 + round * 40; i++) x += i;
			this.Mark("w" + round);
			GSController.Sleep(1);
			this.Mark("s" + round);
		}""", settings={"script": {"script_max_opcode_till_suspend": "500"}})
    assert out == EXPECTED["opcode_budget"]


def test_sleep_as_a_native_metamethod_then_an_error(tmp_path, monkeypatch):
    """``_get = Sleep`` reaches the native through a call site that cannot suspend the VM."""
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		this.Mark("a");
		local t = delegate { _get = GSController.Sleep } : {};
		local ignored = t[1];
		this.Mark("b");
		throw "after sleep";""")
    assert out == EXPECTED["metamethod_error"]


def test_sleep_as_a_native_metamethod_then_a_return(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		this.Mark("a");
		local t = delegate { _get = GSController.Sleep } : {};
		local ignored = t[1];
		this.Mark("b");
		return;""")
    assert out == EXPECTED["metamethod_return"]


def test_sleep_as_a_native_metamethod_inside_an_increment(tmp_path, monkeypatch):
    """``t[1]++`` reads the slot and writes it back in one instruction: if the read were wrongly taken as a
    suspend, the error would come from inside that same instruction."""
    out = run_probe(tmp_path, monkeypatch, """
		GSController.Sleep(1);
		this.Mark("a");
		local t = delegate { _get = GSController.Sleep } : {};
		t[1]++;
		this.Mark("b");""")
    assert out == EXPECTED["metamethod_increment"]


def test_an_ai_that_sleeps_in_its_main_loop(tmp_path, monkeypatch):
    out = run_probe(tmp_path, monkeypatch, """
		for (local i = 0; i < 5; i++) {
			this.Mark("l" + i);
			AIController.Sleep(2 + i);
		}""", api="AI")
    assert out == EXPECTED["ai_loop"]


def test_fps_console_command_stays_sane_when_the_speed_changes(tmp_path):
    """Limited speed, unlimited speed, limited again: every number ``fps`` prints is a small finite value
    (a start time and an end time taken under different rules would give about 1.8e19 ms)."""
    with OpenTTDServer(tmp_path / "inst", ServerConfig(seed=11)) as srv, srv.admin() as admin:
        bridge = Bridge(admin)
        bridge.wait_ready(timeout=30)
        for speed, step in ((100, {"ticks": 40}), (0, {"days": 60}), (100, {"ticks": 40})):
            assert admin.rcon(f"gamespeed {speed}") == [f"Game speed: {speed}"]
            bridge.call("step", timeout=120, **step)
            lines = admin.rcon("fps")
            assert lines and lines[0].startswith("Based on num. data points")
            numbers = [float(x) for line in lines[1:] for x in re.findall(r"(-?\d+\.\d+)(?:fps|ms)", line)]
            assert numbers and all(0.0 <= x < 1e6 for x in numbers), lines
        assert srv.running


# What the default engine does (recorded 2026-11-30, OpenTTD 15.3 with engine/patches).
ALIVE = {"died": False, "errors": [], "alive": True}
EXPECTED: dict[str, dict] = {
    "main_loop": {"marks": [("a", 2), ("b", 5), ("c", 6), ("END", 6)], **ALIVE},
    "nested": {"marks": [("a", 2), ("in", 4), ("b", 4), ("in", 5), ("c", 5), ("END", 5)], **ALIVE},
    "try_catch": {"marks": [("a", 2), ("b", 4), ("caught", 4), ("c", 5), ("END", 5)], **ALIVE},
    "generator": {"marks": [("g1", 2), ("r1", 2), ("g2", 4), ("r2", 4), ("END", 4)], **ALIVE},
    "opcode_budget": {"marks": [("w0", 4), ("s0", 5), ("w1", 8), ("s1", 9), ("w2", 13), ("s2", 14), ("w3", 18),
                                ("s3", 19), ("w4", 24), ("s4", 25), ("w5", 31), ("s5", 32), ("END", 32)], **ALIVE},
    # The exception leaves the script one tick later, after the lookup; the script then runs on and dies of
    # its own error, or of returning from Start. The engine stays up.
    "metamethod_error": {"marks": [("a", 2), ("b", 3)], "died": True, "errors": ["after sleep"], "alive": True},
    "metamethod_return": {"marks": [("a", 2), ("b", 3)], "died": True, "errors": [], "alive": True},
    # The read throws out of the middle of the instruction; the script runs on from the next one.
    "metamethod_increment": {"marks": [("a", 2), ("b", 3), ("END", 3)], **ALIVE},
    "ai_loop": {"marks": [("l0", 1), ("l1", 3), ("l2", 6), ("l3", 10), ("l4", 15), ("END", 21)], **ALIVE},
}
