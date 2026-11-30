# Changelog

## 0.1.2 (unreleased)

Not published yet. The latest published image and Harbor datasets are 0.1.1.

### Fixed

- `railhead waybill-campaign` could resume a game whose runner was still live after a restart of the
  campaign: on Linux, `ps` cut the runner's command line to 80 columns and the run directory check failed.
  The two runners broke the game (verify not clean), and the seed was replaced. A runner now holds a lock
  on its run directory (`runner.lock`), the campaign checks the lock, and a second runner stops at the start.
- One version. `railhead.__version__` is the single source: `pyproject.toml` reads it, the default image
  tag and the Harbor task version derive from it, and the image workflow passes it as the build argument
  `RAILHEAD_VERSION`. The image build stops if the two differ, and a `v*` tag must name the same version.
  The `0.1.1` image reported `0.1.0`, and `railhead export` named the `0.1.0` image, which has no start states.
- The 25 ten-year arena tasks (`arena-train-0201` to `-0229`, `arena-dev-0212` to `-0233`) told the agent
  the linear tycoon scale ("a simple scripted truck route scores 0.5"). They are scored on the log scale;
  the briefing now says so. Rewards and certificates are unchanged (`railhead recheck`: 25 of 25 match).
- The quick start and the reference documents used task IDs that no longer exist. A unit test now checks
  every task ID, relative link and image path in `README.md` and `docs/*.md`.
- `railhead view` opened only when a display named "LG" was connected, and ignored `--bounds`. It now
  falls back to the main display, parses `--bounds x,y,w,h`, and gives each `osascript` call a timeout.

### Added

- The Waybill exchange in Bend 2 (`bend/exchange/`, `docs/WAYBILL-BEND.md`): a second, independent implementation
  of the exchange replay core (ledger, contracts, settlement, tenders' awards, obligations, every record op). For any
  log it must give the same final state or the same error code as the Python exchange, byte for byte;
  `railhead waybill-bend verify` checks logs and `railhead waybill-bend corpus` writes a seeded test corpus. 19 laws
  are proven and checked by Bend's proven kernel, among them ledger conservation. A CI job installs the pinned
  compiler (`bend/install-bend.sh`, sha-checked), checks the proofs and runs the differential tests. The
  pre-registered campaign still runs the Python exchange.
- Waybill, a shared world for several agents (`docs/WAYBILL.md`). Several companies play one OpenTTD world
  on one lockstep clock (log v3, coordinator, replay, `verify_multi`), each in a franchise region. A contract
  exchange (`docs/WAYBILL-EXCHANGE.md`) settles tenders, supply contracts and licences by replay; licence fees
  are quarterly obligations, collected automatically in the `enforced` arm and paid voluntarily in
  `cheap_talk`. `railhead waybill-run` plays one game with one harness session for each company (sandboxed,
  budgeted, resumable) and writes `result.json`; `rescore` reads old logs under exchange rules 2.
  `railhead waybill-analyze` computes the pre-registered metrics (`docs/WAYBILL-ANALYSIS.md`; the
  pre-registration in `docs/WAYBILL-PREREG.md` is locked, hash in `docs/data/waybill-prereg.sha256`); `railhead waybill-deliveries` replays a run with
  cargo monitors on every company and cross-region need for the H3 cargo and H4 market-share measures.
  `railhead waybill-cinema` renders video and
  stills of a verified run from its replay. Three pilots and the preflight are in `docs/WAYBILL-PILOT.md`; no held-out results yet.
- `railhead waybill-campaign plan|run|status`: all games of a Waybill schedule, several at a time, each
  game's Claude seats on one login of an account pool with a dollar cap for each account and a global cap
  (`docs/WAYBILL.md` section 14). It adopts and resumes games, applies the prereg exclusion rules, replaces
  both arms of an excluded seed with the next accepted seed, and records the cost, the code commit and the
  account of each game in its own state file (never in `result.json`). `waybill-run` takes
  `--claude-profile DIR` (the login of a `CLAUDE_CONFIG_DIR`, kept in `run.json` for every resume) and
  `--sandbox-deny A,B`. The dollar-cap meter skips events of another game on a reused OTLP port.
- Action log version 2 and a stricter replay (`docs/VERIFICATION.md`). Every record, `meta` included, must
  sit at the replayed tick with the next `seq`; every wait must carry a checksum and stay inside the
  horizon; `meta` arguments must pass the daemon's schema. In a v2 log each `meta` record also enters the
  later wait checksums as a digest, so a promise cannot be added or changed after the play. The threat model
  lists every attack with its status and its test. Five known gaps were strict `xfail` tests in
  `tests/unit/test_redteam.py`. Three are now closed (fork budget reset, oversized log, late abstain); two
  remain `xfail` (cutting the log before a failed promise, and a rewind by cutting the log and restarting
  the daemon): both need a log-head record that the agent cannot write (`docs/VERIFICATION.md` section 6).
- `railhead stats`: differences between players across maps, with a bootstrap over maps and an exact sign
  test (`docs/SEEDGAMES.md`, 23 more verified games on ten maps).
- `railhead anchor`: community script AIs as a ceiling on a task (`docs/ANCHORS.md`).
- `railhead timelapse`: a video of an arena's networks growing, every frame from a replay
  (`docs/TIMELAPSE.md`).
- `railhead ab`: the same models on the same tasks under two checkouts, with behaviour metrics and a
  `manifest.json` and `events.jsonl` for each game (`docs/AB.md`). `railhead arena-run` takes
  `script:<path>` as a scripted player.
- Water and rail made findable (`docs/MODES.md`): `rh map layer=dock`, the `step=8` overview map, more
  detail in `rh tile` and `rh catchment`, corrections in error messages, and scripted ferry and train
  oracles. `docs/USAGE.md` has a procedure for a ship route and one for a train route.
- `LICENSE` (MIT), `LICENSES/GPL-2.0-only.txt` and `NOTICE`, which says which paths are under which licence.
  The image carries the licence texts of OpenTTD, its third-party parts and OpenGFX, the upstream commit,
  the engine patches and build script, and a written offer of the source code (`/opt/railhead/licenses/`).
- `docs/TASKS.md`: the opaque task ID format and the `arena` family.
- `docs/USAGE.md`: how to make and publish the two Harbor datasets.
- README: results at a glance, and what the arena does not show.
- `engine/build.sh` takes `CXX_FLAGS` and `EXTRA_PATCHES` to build a variant engine into its own tree, and
  `engine/optional/0004-stdin-poll.patch` is one such patch (about 11% faster on an M4 Max, same checksums).
  The default build is unchanged, so sealed tasks pin the same engine binary.
- Three more optional engine patches (`engine/optional/0005` to `0007`). `0005`: a script that calls `Sleep` is
  suspended with the suspend flag of the Squirrel VM, not with a C++ exception; the bridge GameScript sleeps one
  tick at a time, so the default engine unwound one exception in each game tick. `0006`: a dedicated server at
  unlimited speed does not measure frame rates. `0007`: a dedicated server does not compute viewport positions for
  aircraft shadows, rotors and effect vehicles. With all four optional patches one server stepped a new
  512 x 512 game in 1.76 ms per game day (4.3 with the default engine) and a game with 148 aircraft in 4.08
  (7.4), on an M4 Max. The game is unchanged: the same savegame, byte for byte, after 728 game days on five
  saves, and 1558 of 1558 oracle certificates in `railhead recheck`. `docs/USAGE.md` has the procedure and the
  limits of each patch. `tests/integration/test_engine_optional_patches.py` checks that scripts which call
  `Sleep` do the same thing, tick by tick, as on the default engine.

### Changed

- Scoring. A log that a deterministic replay contradicts now gets `rejected = 1` and reward 0: when a
  checksum differs, the verifier replays a second time, and if the two replays agree the log is false. It
  used to be reported as a divergence (`valid = 0`), which a trainer drops. Two replays that disagree with
  each other still give `valid = 0`.
- `python -m railhead.verify` accepts only v2 logs. Old logs, such as the Arena 2 games, need
  `--min-log-version=1`.
- The daemon keeps the fork budget in `run/forks.json`, so a restart does not reset it. When the engine
  stops answering, the daemon rebuilds the world from the log and replies `ERR_INFRA`.
- A build on water or on the low side of a shore now fails with `ERR_CANNOT_BUILD_ON_WATER`. It was
  `ERR_TUNNEL_CANNOT_BUILD_ON_WATER`, the engine's name, which misled players (no tunnel was involved). Only
  `bridge.tunnel` keeps the old code. Code that matches on the old code must accept both. Replay is not
  affected: it compares success or failure, not the code.
- CI caches the installed engine directory, builds it once per change to `engine/`, and runs `ruff check`
  (ruff pinned to 0.17.4).
- The internal working ledger under `thoughts/` is no longer tracked.
