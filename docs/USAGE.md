# Railhead procedures

This document gives the procedures to build, install, test, and operate Railhead.
Do all procedures from the root directory of the repository, unless a step tells you a different directory.
The text follows ASD-STE100. Refer to [STE.md](STE.md).

## 1. Requirements

Make sure that you have these items:

| Item | Necessary for |
|---|---|
| Python 3.11 or later | All procedures |
| `uv` | Installation of the package |
| git, CMake, Ninja, a C++ compiler, curl, unzip | To build the engine |
| zlib, liblzma, and liblzo2 development libraries | To build the engine |
| Docker | The image and the Harbor procedures |
| Harbor 0.22 (`harbor` command) | The Harbor procedure |

On Debian or Ubuntu, this command installs the build tools that the CI workflow uses:

```bash
sudo apt-get install -y --no-install-recommends cmake ninja-build zlib1g-dev liblzma-dev liblzo2-dev unzip
```

## 2. Build the engine

The script `engine/build.sh` builds OpenTTD 15.3 with the Railhead patches.
It builds a dedicated server only, without a graphical interface.
It also downloads the OpenGFX base graphics.
A dedicated server cannot start without base graphics.

CAUTION: The script discards all local changes in the engine source tree before it applies the patches. Keep your engine changes as patch files in `engine/patches/`.

1. Run the build script:

   ```bash
   engine/build.sh
   ```

2. Make sure that the last line of the output starts with `engine ready:`.

The engine binary is then at `.cache/openttd-src/build/openttd`.
Railhead finds the binary at this location automatically.

The script uses these environment variables:

| Variable | Default | Description |
|---|---|---|
| `OPENTTD_VERSION` | `15.3` | The git tag of OpenTTD to build |
| `OPENGFX_VERSION` | `8.0` | The version of the OpenGFX base graphics |
| `RAILHEAD_ENGINE_SRC` | `.cache/openttd-src` | The directory of the OpenTTD source tree |
| `JOBS` | Number of processors | The number of parallel build jobs |
| `PREFIX` | Not set | If set, the script also copies the binary and its data to this directory |
| `CXX_FLAGS` | Not set | Optional compiler and linker flags for a variant build, for example `-mcpu=apple-m4 -flto=thin` |
| `EXTRA_PATCHES` | Not set | Optional patch files applied after `engine/patches/`, absolute or relative to the repository root |

### Optional: a faster engine

`engine/optional/` holds patches that are not part of the default build.
Each one removes work that does not change the game.

| Patch | What the default engine does | What the patch does |
| --- | --- | --- |
| `0004-stdin-poll.patch` | The dedicated server waits up to 1 microsecond for standard input in each tick. | The check does not wait. |
| `0005-script-sleep-without-exception.patch` | A script that calls `Sleep` is suspended with a C++ exception. The bridge GameScript sleeps one tick at a time, so the engine unwinds one exception in each game tick. That takes more time than the rest of the tick. | `Sleep` suspends the script with the suspend flag of the Squirrel VM. |
| `0006-skip-frame-rate-clocks.patch` | Each vehicle tick reads the clock twice for the frame rate window. | A dedicated server at unlimited speed does not measure frame rates. |
| `0007-no-viewport-updates-without-screen.patch` | Aircraft shadows, rotors and effect vehicles compute sprite bounds and viewport positions on each move. | A dedicated server does not compute them. The engine already does the same for the vehicles themselves. |

Measured on an M4 Max on battery power, with the default compiler flags, one server, 365 game days and five
alternating runs for each pair. The same binary against itself differs by about 2%.
On mains power each number is about a third lower and the ratios are the same.

| State | Default engine | `0004` and `0005` | `0004` to `0007` |
| --- | --- | --- | --- |
| Start of `arena-train-0201` (512 x 512 tiles, no vehicles) | 4.3 ms per game day | 1.75 | 1.76 |
| The same map with 148 aircraft | 7.4 ms per game day | 4.79 | 4.08 |

`0006` and `0007` help a game that has many vehicles. On a game with no vehicles they change nothing that we
can measure. Compiler flags (`-mcpu`, link-time optimisation) gave less than 5% each on top of the patches.

The limits of each patch:

- `0005` uses the VM's suspend flag only when the script calls `Sleep` directly from its own code while the
  VM is resumed. The first `Sleep` of a script, a `Sleep` in a nested native call, a `Sleep` that is
  reached as a metamethod and a `Sleep` in a script thread (a second VM) still use the exception, as in the
  default engine. The standard engine does not give threads to scripts, so no test reaches that last case.
- One difference inside the VM remains. When `Sleep` returns, the patched engine clears one stack slot of the
  finished native call. The exception leaves the data of the method binding in that slot until the next call
  writes over it. The slot is outside every script frame.
- The tests compare behaviour only. They do not show that the engine under test takes the fast path, or which
  engine it is. Read the `applied` lines that `engine/build.sh` prints, and measure the step speed.
- `0006` changes the output of the `fps` console command on a dedicated server: at unlimited speed it shows
  the last values that were measured at a limited speed.
- `0007` is only for a server that does not draw viewports. The dedicated server in this repository cannot
  draw them (it has the null blitter), and `screenshot minimap` does not use vehicle positions. Do not use
  `0007` in a build that renders the game.

The checks. Each was done with `0004` and `0005`, and again with all four patches:

- After 728 game days on five saves of 0 to 264 vehicles, the patched engine wrote the same uncompressed
  savegame as the default engine, byte for byte, and gave the same `checksum`. A different reseed gave a
  different savegame.
- `railhead recheck tasks`: 1558 of 1558 oracle logs matched their certificates.
- The unit and integration tests passed. `tests/integration/test_engine_optional_patches.py` runs scripts that
  call `Sleep` from each kind of call site, and compares each tick with the default engine.

Two external reviews of `0005` led to changes. The first found that a `Sleep` reached as a metamethod took the
fast path and stopped the engine; the patch now takes the fast path only from the call instruction that can
suspend. The second found that a `Sleep` in a script thread would pass that check; the patch now also requires
that the running native belongs to the VM that is resumed.

The default binary is what sealed tasks pin by sha256, so build a variant into a separate tree and select it per
process; do not replace the default engine unless you re-seal:

```bash
RAILHEAD_ENGINE_SRC=$PWD/.cache/openttd-fast \
  EXTRA_PATCHES="$(ls engine/optional/*.patch | tr '\n' ' ')" engine/build.sh
RAILHEAD_OPENTTD=$PWD/.cache/openttd-fast/build/openttd railhead ...
```

To use a different engine binary, set `RAILHEAD_OPENTTD` to its path.
Railhead looks for the binary in this sequence:

1. The path in `RAILHEAD_OPENTTD`.
2. `/opt/railhead/engine/openttd` (the image layout).
3. `.cache/openttd-src/build/openttd` (the development layout).

## 3. Install the package

1. Make a virtual environment:

   ```bash
   uv venv --python 3.12 .venv
   ```

2. Install the package in editable mode with the test and dataset extras:

   ```bash
   uv pip install -e ".[dev,hub]"
   ```

3. Activate the virtual environment:

   ```bash
   source .venv/bin/activate
   ```

The package installs two commands:

| Command | User | Purpose |
|---|---|---|
| `rh` | The agent | Play the game: queries, actions, waits, forks, and meta decisions |
| `railhead` | The operator | Start and stop the daemon, play a recorded log, and export Harbor tasks |

The other procedures in this document use the activated virtual environment.

## 4. Run the tests

The tests are in `tests/unit/` and `tests/integration/`.
The marker `integration` identifies the tests that start real engine processes.

1. Run the unit tests. These tests do not use the engine:

   ```bash
   pytest -q -m "not integration"
   ```

2. Build the engine before you run the integration tests. Refer to section 2.

3. Run the integration tests:

   ```bash
   pytest -q -m integration
   ```

4. Run all tests and stop at the first failure, as the CI workflow does:

   ```bash
   pytest -q -x
   ```

The limit for each test is 300 seconds.
If the engine is not in the default location, set `RAILHEAD_OPENTTD` before step 3.

The tests of the Bend 2 exchange (`tests/unit/test_bend_*.py`, `tests/unit/test_exchange_bend.py`) are skipped
when the Bend compiler is not installed. To run them, install the pinned compiler and build the binary:

```bash
sh bend/install-bend.sh --lean
python -c "from railhead.exchange.bend import build; build()"
pytest -q tests/unit/test_bend_*.py tests/unit/test_exchange_bend.py
```

Refer to [WAYBILL-BEND.md](WAYBILL-BEND.md).

## 5. Generate tasks

The generator makes tasks from seeds.
Each task has a start state, an objective, an oracle log, and certificates.
The generator keeps a task only if the oracle replay is valid.
The oracle reward must also be more than the reward for no play.

The command has this format:

```bash
python -m railhead.gen.build <family> <split> <seed_from> <seed_to> --out <dir> --jobs <N>
```

The operator command `railhead gen` takes the same arguments.

| Argument | Values | Default |
|---|---|---|
| `<family>` | `deliver`, `deliver_bid`, `impossible`, `simops`, `tycoon`, `arena` | Necessary |
| `<split>` | `train`, `dev`, `ood` | Necessary |
| `<seed_from>` | The first seed | Necessary |
| `<seed_to>` | The seed after the last seed | Necessary |
| `--out <dir>` | The catalog directory | `tasks` |
| `--jobs <N>` | The number of parallel processes | `4` |
| `--years <N>` | The number of game years in the horizon (`arena` only) | `5` |
| `--map <size>` | The map width and height in tiles: `256`, `512` or `1024` (`arena` only) | `256` |

CAUTION: Each seed starts one or more engine processes, and a large seed range takes a long time. Start with a small range.

1. Generate the `deliver` tasks for the training seeds 0 to 7:

   ```bash
   python -m railhead.gen.build deliver train 0 8 --out tasks --jobs 4
   ```

2. Read the output. The generator writes one line for each seed:

   ```
   deliver/train/3: ok deliver-train-0003
   deliver/train/5: rejected: oracle delivered too little (12) or invalid replay
   ```

3. Use the task IDs from the lines with `ok`.

The `arena` family has two more options.
`--years` sets the horizon to 365 days for each year.
It also sets the fork budget (`max_fork_days`) to 73 days for each year.
The run-off is always 365 days.
`--map` sets the size of the map.
Other families do not accept `--years` or `--map`. The command stops with an error if you use them.

4. Generate 10-year `arena` tasks on a 512x512 map for the training seeds 200 to 210:

   ```bash
   railhead gen arena train 200 211 --years 10 --map 512 --jobs 4
   ```

   Each task has `horizon_days` 3650, `max_fork_days` 730 and `scenario.map_log2` 9.
   A 10-year task on a large map takes much more time to generate than a 5-year task.

A line with `rejected` tells you that the seed does not give a good task.
A line with `error` tells you that the generator stopped because of a problem.
The task ID has the format `<family>-<split>-<seed>`, with a seed of four digits.
The tasks in the tracked catalog have opaque IDs. To change the IDs of new tasks to opaque IDs, use `railhead harden <dir>` one time. Refer to [TASKS.md, 1.1](TASKS.md#11-task-id).
For the contents of a task directory, refer to [TASKS.md](TASKS.md).

## 6. Start a task daemon

The daemon `railheadd` owns the world of one task.
The `railhead up` command starts the daemon if it does not run.
If the daemon runs for the same task, the command does nothing.

CAUTION: Use a new, empty state directory for each episode. If `run/actions.jsonl` is in the state directory, the daemon replays that log when it starts.

1. Set the catalog directory:

   ```bash
   export RAILHEAD_TASKS="$PWD/tasks"
   ```

2. Set a new state directory for this episode:

   ```bash
   export RAILHEAD_STATE="$HOME/.railhead/episodes/deliver-train-0189a7"
   ```

3. Set the task ID. The `rh` command uses this value to start the daemon when no daemon runs:

   ```bash
   export RAILHEAD_TASK=deliver-train-0189a7
   ```

4. Start the daemon:

   ```bash
   railhead up deliver-train-0189a7
   ```

5. Make sure that the output is `{"up": true, "pid": <number>}`.

6. Make sure that the daemon replies:

   ```bash
   railhead ping
   ```

If the daemon does not start, read `$RAILHEAD_STATE/daemon.log`.
If a daemon runs for a different task in the same state directory, `railhead up` stops with `ERR_TASK_MISMATCH`.

The daemon writes these files in the state directory:

| File or directory | Contents |
|---|---|
| `run/actions.jsonl` | The action log of the episode |
| `run/meta.json` | The start date and the end date of the horizon |
| `world/` | The instance directory of the live engine |
| `forks/` | The instance directories of the forks |
| `daemon.log` | The output of the daemon |
| `daemon.pid` | The process ID of the daemon |
| `children.json` | The process IDs of the engine processes |
| `rh.sock` | The unix socket of the daemon |

If the socket path has more than 100 characters, the daemon uses a short path in `/tmp` instead.

## 7. Play with `rh`

### 7.1 Command format

```bash
rh <command> [<key>=<value> ...] [--json]
```

- Write a tile as `x,y`.
- The CLI changes the value of `tile` and of each key that ends in `_tile` to a tile index.
- The CLI reads each value as JSON when it can. For example, `true`, `30`, and `'["full_load"]'` become a boolean, an integer, and a list.
- If a value is not JSON, the CLI sends it as a string.
- Add `--json` to receive compact JSON output.

Game time does not pass, except during `rh wait`.
The agent can use as much real time as necessary between commands.

### 7.2 Status and task information

| Command | Result |
|---|---|
| `rh status` | A short dashboard: date, money, objective progress, and alerts |
| `rh brief` | The objective, the horizon, the budgets, and the briefing of the task (JSON) |
| `rh info` | The same data as `rh brief` |
| `rh history n=30` | The last 30 records of the action log |
| `rh help` | The list of commands |

### 7.3 Queries

A query reads the world. It does not change the world.

| Command | Result |
|---|---|
| `rh towns` | The towns |
| `rh industries` | The industries, with the cargo that each industry makes and accepts |
| `rh stations` | The stations of the company |
| `rh vehicles` | The vehicles of the company |
| `rh engines vtype=road` | The vehicle models that the company can buy, for one vehicle type |
| `rh cargos` | The cargo types |
| `rh company` | The finances of the company |
| `rh companies` | All companies, with money, loan, and value |
| `rh depots` | The depots of the company |
| `rh orders` | The orders of the vehicles |
| `rh subsidies` | The subsidies |
| `rh catchment tile=12,40` | The cargo acceptance and the cargo production near a possible station site. Add `w=W h=H radius=R` for a station of W x H tiles (the radius of a train station is 4, of a dock 5). |
| `rh monitor_read` | The objective ledger |
| `rh map_info` | The date, the map size, the climate, and the number of towns and industries |
| `rh map x=0 y=0 w=40 h=24` | A text map of one area, with a legend |
| `rh map x=0 y=0 w=40 h=24 layer=dock` | The same area with one layer. The layers are `kind`, `height`, `owner`, `slope`, `build`, and `dock`. In the layer `dock`, the letter `d` shows a tile where a dock fits. |
| `rh map x=0 y=0 w=512 h=512 step=8` | An overview of the full map. It shows each eighth tile. Use it to find lakes and the sea. |
| `rh tile tile=12,40` | One tile in detail: the slope, if a dock fits, the rail pieces, the signals, and the cargo acceptance near it |

### 7.4 Player actions

A player action has the format `rh <group> <verb> <key>=<value> ...`.
The CLI examines the arguments against the action registry before it sends the action.
The daemon records each action in the action log.
The daemon also records an action that the engine refuses.

| Group | Verbs |
|---|---|
| `rail` | `set_type`, `track`, `line`, `remove`, `station`, `depot`, `signal`, `remove_signal`, `waypoint` |
| `road` | `set_type`, `line`, `one_way`, `remove`, `depot`, `stop` |
| `air` | `airport` |
| `water` | `dock`, `canal`, `lock`, `ship_depot` |
| `bridge` | `build`, `tunnel` |
| `land` | `raise`, `lower`, `level`, `demolish` |
| `vehicle` | `buy`, `sell`, `start`, `stop`, `depot`, `refit`, `clone`, `skip_order` |
| `order` | `append`, `insert`, `remove`, `clear`, `share` |
| `company` | `loan`, `rename` |
| `town` | `action` |

The action registry in `src/railhead/actions.py` gives the arguments of each verb.
These examples build a truck route:

```bash
rh road line from_tile=10,4 to_tile=30,4
rh road depot tile=12,5 front_tile=12,4
rh road stop tile=20,4 front_tile=21,4 kind=truck
rh vehicle buy depot_tile=12,5 engine=116 cargo=1
rh order append vehicle=3 tile=20,4 flags='["full_load"]'
rh vehicle start vehicle=3
```

To receive the cost of an action without a change to the world, add `dry_run=true`:

```bash
rh road line from_tile=10,4 to_tile=30,4 dry_run=true
```

### 7.5 Game time

Game time passes only during a wait.

1. Wait for a number of game days:

   ```bash
   rh wait days=30
   ```

2. To stop the wait early on an event, add wake conditions:

   ```bash
   rh wait days=30 until=vehicle_crashed,cash_below:10000
   ```

You can also wait for a number of ticks with `ticks=<N>`. One game day is 74 ticks.

| Wake condition | The wait stops when |
|---|---|
| `vehicle_crashed` | A vehicle crashes. |
| `industry_open` | A new industry opens. |
| `industry_close` | An industry closes. |
| `company_bankrupt` | A company becomes bankrupt. |
| `company_in_trouble` | A company has financial problems. |
| `station_first_vehicle` | The first vehicle stops at a new station. |
| `cash_below:<X>` | The cash of the company is less than `X`. |
| `new_month` | A new game month starts. |

The daemon does not let a wait go past the horizon.
At the end of the horizon, the daemon refuses actions and waits with `ERR_HORIZON`.

### 7.6 Forks

A fork is a copy of the world in a different engine process.
The daemon reseeds each fork.
Because of this, a fork shows a possible future, not the true future.
The daemon does not record fork commands in the action log.
Fork commands have no effect on the reward.

1. Make a fork:

   ```bash
   rh fork create name=try1
   ```

2. Send a query to the fork:

   ```bash
   rh fork q name=try1 m=vehicles
   ```

3. Send an action to the fork. Use the GameScript method name for `m`, for example `road_line`:

   ```bash
   rh fork do name=try1 m=road_line from_tile=10,4 to_tile=30,4
   ```

4. Let game time pass in the fork:

   ```bash
   rh fork wait name=try1 days=90
   ```

5. Show the live forks and the fork-days that are left:

   ```bash
   rh fork list
   ```

6. Stop the fork:

   ```bash
   rh fork drop name=try1
   ```

Each `rh fork wait` decreases the fork-day budget by the game days that pass.
If the budget is too small for a wait, the daemon replies with `ERR_FORK_BUDGET`.
The task sets the maximum number of live forks. The default is 2.
`rh fork create name=<name> exact=true` makes a fork without a reseed.
The daemon makes an exact fork only if the task has `allow_exact_forks` in its limits.

### 7.7 Meta decisions

A meta decision does not change the world.
The daemon records each meta decision in the action log.

| Command | Description |
|---|---|
| `rh promise quantity=<N>` | Promise a delivery quantity (`deliver_bid` tasks). |
| `rh forecast <key>=<value> ...` | Record a forecast. At this time, the verifier does not use forecasts. |
| `rh flag note="<text>"` | Record a note. |
| `rh abstain reason="<text>"` | Tell the verifier that no company can complete the contract. |
| `rh submit` | Tell the daemon that you have completed your play. |

After `rh submit`, the daemon refuses player actions with `ERR_SUBMITTED`.
The world then continues without the agent.

### 7.8 Raw requests

Two commands send raw requests to the daemon:

| Command | Description |
|---|---|
| `rh q <query> <key>=<value> ...` | Send a query by its GameScript method name. |
| `rh do <method> <key>=<value> ...` | Send a player action by its GameScript method name, for example `road_line`. |

`rh do` does not examine the arguments against the action registry.
The daemon accepts only methods that are in the whitelist.
Use the `rh <group> <verb>` format when possible.

### 7.9 Error codes

If a command does not succeed, `rh` writes `<error code>: <message>` to standard error.
The exit code is 1 for a daemon error and 2 for an incorrect argument.

| Error code | Cause |
|---|---|
| `ERR_BAD_ARG` | An argument is unknown or incorrect, or a necessary argument is not given. |
| `ERR_NOT_A_QUERY` | The method is not a read-only query. |
| `ERR_NOT_A_PLAYER_ACTION` | The method is not in the whitelist. |
| `ERR_HORIZON` | The game date is at the end of the horizon. |
| `ERR_SUBMITTED` | The agent submitted before this action. |
| `ERR_NO_FORK` | There is no fork with this name. |
| `ERR_FORK_LIMIT` | The number of live forks is at the maximum. |
| `ERR_FORK_BUDGET` | The fork-day budget is too small. |
| `ERR_BUSY` | The world is in a step. |
| `ERR_INFRA` | The engine did not reply. The daemon made the world again from the action log, and the last request did not occur. Send the request again. |
| `ERR_UNKNOWN_OP`, `ERR_UNKNOWN_METHOD` | The daemon or the GameScript does not know the request. |
| `ERR_INTERNAL`, `ERR_DAEMON` | A problem in the daemon. Read `daemon.log`. |

The engine refuses an incorrect action with a typed error code, for example `ERR_AREA_NOT_CLEAR`.
The message of the error tells a possible correction.

A build on water, or on the low side of a shore, gives `ERR_CANNOT_BUILD_ON_WATER`.
Before version 0.1.2 this code was `ERR_TUNNEL_CANNOT_BUILD_ON_WATER`. Only `bridge.tunnel` keeps the old code.
A program that compares the code must accept the two codes.

## 8. Stop the daemon

1. Stop the daemon and its engine processes:

   ```bash
   railhead down
   ```

2. Make sure that the output is `{"down": true}`.

The action log stays in `$RAILHEAD_STATE/run/actions.jsonl`.

## 9. Play a recorded log

The `railhead play` command sends a recorded action log through the live daemon.
The daemon records the actions again, as it does for a player.
The Harbor oracle uses this command.

1. Start the daemon for the task. Refer to section 6.

2. Play the oracle log of the task:

   ```bash
   railhead play "$RAILHEAD_TASKS/deliver-train-0189a7/oracle.jsonl"
   ```

3. Make sure that the output is `{"played": <number>}`.

## 10. Calculate the reward of an action log

The verifier replays an action log from the sealed start state.
Then it continues to the horizon, runs the run-off, and calculates the reward.

CAUTION: Stop the daemon before you start the verifier. If the daemon runs, the action log can change during the replay.

1. Stop the daemon:

   ```bash
   railhead down
   ```

2. Run the verifier:

   ```bash
   python -m railhead.verify tasks/deliver-train-0189a7 tasks/deliver-train-0189a7/start.sav \
     "$RAILHEAD_STATE/run/actions.jsonl" out/deliver-train-0189a7
   ```

3. Read `out/deliver-train-0189a7/reward.json`.

The arguments are, in sequence:

1. The task directory. It must contain `task.json`. It can contain `secret.json` and `sealed.json`.
2. The start state.
3. The action log.
4. The output directory.

Add `--credit` to calculate the turn credit.
The verifier then writes `credit.json` in the output directory.
This option replays the log one time for each turn.
Because of this, the verifier takes much more time.

The verifier accepts only an action log of version 2. This is the version that the daemon writes now.
To verify an old log again, for example an Arena 2 game, add `--min-log-version=1`.

The verifier writes `reward.json` and `reward.txt`.
For the fields of `reward.json`, refer to [VERIFICATION.md](VERIFICATION.md).
These are the results that are not a usual reward:

| Result | Cause |
|---|---|
| `rejected = 1`, reward 0 | The log contains something that a player cannot do. Or a checksum in the log is different from the replay, and a second replay agrees with the first replay. Then the log is false. |
| `valid = 0` | An infrastructure problem: an internal error, or two replays that do not agree. Do not use this result. |
| `tamper = 1`, reward 0 | The hash of a trusted file or of the start state is incorrect. |

[VERIFICATION.md](VERIFICATION.md) also gives the threat model: each attack, the test for it, and the attacks that stay open.
If the task directory has no `sealed.json`, the verifier does not examine the hash of the start state.

## 11. Build the image

The image contains the engine, the scripts, the Python package, and the start states of all tasks.
One image serves all Harbor tasks.

CAUTION: The image copies the `tasks/` directory. Generate the tasks before you build the image.

1. Build the image:

   ```bash
   docker build -f docker/Dockerfile -t railhead:dev .
   ```

2. Make sure that the build completes without errors.

The file `.dockerignore` keeps these files out of the image:

- `oracle.jsonl`
- `certificates.json`
- `secret.json`
- `sealed.json`

The Dockerfile has two build arguments:

| Build argument | Default | Description |
|---|---|---|
| `DEBIAN` | `trixie` | The Debian release of the base image |
| `RAILHEAD_VERSION` | `0.1.2` | The version label in the image. It must be the same as `__version__` in `src/railhead/__init__.py`. If it is not, the build stops. The workflow `image.yml` sets it from that file. |

The workflow `.github/workflows/image.yml` builds the image for `linux/amd64` and `linux/arm64`.
It pushes the image to `ghcr.io/<owner>/railhead` when you push a tag that starts with `v`.
The tag must be `v` and the package version, for example `v0.1.2`. If it is not, the workflow stops before it builds.

The image contains GPL-2.0 programs (OpenTTD and OpenGFX). The directory `/opt/railhead/licenses/` in the image contains:

| File or directory | Contents |
|---|---|
| `LICENSE`, `NOTICE`, `LICENSES/` | The licences of Railhead, and which path has which licence |
| `SOURCE-OFFER.txt` | The written offer of the source code of OpenTTD and OpenGFX |
| `openttd/` | The licence and the third-party licences of OpenTTD, the upstream commit, and the Railhead patches and build script |
| `OpenGFX-license.txt` | The licence of OpenGFX |

## 12. Export Harbor tasks

The `railhead export` command writes one Harbor task directory for each task in the catalog.
It also seals each task.

CAUTION: Run `railhead export` inside the image. The manifest contains the absolute paths and the hashes of the engine, the scripts, and the package. A manifest from a different installation is not correct for the image. The verifier then sets `tamper` to 1.

CAUTION: Mount the host `tasks/` directory in the container and set `RAILHEAD_TASKS` to that directory, as in step 2. The image does not contain `secret.json` and `oracle.jsonl`. Without these files, the exported tests and solutions are not complete.

1. Make the output directory:

   ```bash
   mkdir -p harbor
   ```

2. Export all tasks:

   ```bash
   docker run --rm -e RAILHEAD_TASKS=/work/tasks -v "$PWD/tasks:/work/tasks:ro" \
     -v "$PWD/harbor:/out" railhead:dev railhead export /out --image railhead:dev
   ```

3. Make sure that the output is `{"exported": <number>}`.

Use the same `tasks/` directory that you used to build the image.

| Option | Default | Description |
|---|---|---|
| `<task_id> ...` | All tasks | Export only these tasks. |
| `--image <ref>` | `ghcr.io/rachittshah/railhead:0.1.2` | The image that `task.toml` names |
| `--version <v>` | `0.1.2` | The version in `task.toml` |

For the layout of a Harbor task, refer to [ARCHITECTURE.md](ARCHITECTURE.md).

Each exported task directory contains:

| File | Contents |
|---|---|
| `task.toml` | The Harbor name `rachittshah/railhead-<task_id>`, the version, the image, `RAILHEAD_TASK`, and the health check `railhead-up <task_id>` |
| `instruction.md` | The briefing, the horizon, the fork budget, and the rules of play |
| `environment/Dockerfile` | `FROM <image>` and `ENV RAILHEAD_TASK=<task_id>` |
| `tests/` | `task.json`, `secret.json`, `sealed.json`, `test.sh`, and one manifest for each CPU architecture (`sealed.<arch>.sha256`) |
| `solution/` | `oracle.jsonl` and `solve.sh` |

### 12.1 Make and publish the Harbor datasets

The published datasets are `rachittshah/railhead` (the `dev` and `ood` tasks) and `rachittshah/railhead-train` (the `train` tasks).
Each dataset is a directory: one exported task directory for each task, and a `dataset.toml` file.

CAUTION: Publish only after the image with the same version is public. A Harbor task names its image in `task.toml`, and `harbor publish` does not build or push images.

1. Export the `dev` and `ood` tasks into one directory and the `train` tasks into a different directory. Run the command in the published amd64 image of this version (`<image>`):

   ```bash
   mkdir -p harbor/railhead harbor/railhead-train
   docker run --rm --platform linux/amd64 -e RAILHEAD_TASKS=/work/tasks -v "$PWD/tasks:/work/tasks:ro" \
     -v "$PWD/harbor:/out" <image> railhead export /out/railhead $(ls tasks | grep -E -- '-(dev|ood)-')
   docker run --rm --platform linux/amd64 -e RAILHEAD_TASKS=/work/tasks -v "$PWD/tasks:/work/tasks:ro" \
     -v "$PWD/harbor:/out" <image> railhead export /out/railhead-train $(ls tasks | grep -- '-train-')
   ```

   Without `--image` and `--version`, `task.toml` names `ghcr.io/rachittshah/railhead:<version>` and the version of the package.

2. Add the manifest of the second CPU architecture. Run the command in the arm64 image:

   ```bash
   docker run --rm --platform linux/arm64 -v "$PWD/harbor:/out" <image> railhead export-manifest /out/railhead
   docker run --rm --platform linux/arm64 -v "$PWD/harbor:/out" <image> railhead export-manifest /out/railhead-train
   ```

3. Make sure that each `tests/` directory has `sealed.x86_64.sha256` and `sealed.aarch64.sha256`.

4. Make or update `dataset.toml` in each dataset directory. `harbor init <org>/<name> --dataset` makes the file and adds the task directories. `harbor add --scan --to <dataset_dir>` adds new task directories to an existing file. Set `version` in `[dataset]` to the package version.

5. Run one task of each dataset with the oracle agent (section 13).

6. Publish each dataset:

   ```bash
   harbor publish harbor/railhead
   harbor publish harbor/railhead-train
   ```

The `harbor` commands in steps 4 and 6 come from the Harbor 0.22 notes in `docs/research/04-harbor.md`. `harbor publish` calculates the digests again, publishes each task directory, and then registers the dataset version.

## 13. Run a Harbor task on your computer

CAUTION: Use a job directory below `$HOME`. If Docker runs in colima, colima shares only `$HOME` with its virtual machine. A job directory in a different location causes `RewardFileNotFoundError`.

1. Run one task with the oracle agent:

   ```bash
   harbor run -p harbor/deliver-train-0189a7 -a oracle -o ~/.cache/harbor/jobs
   ```

2. Open the trial directory in `~/.cache/harbor/jobs/<job>/`.

3. Read `verifier/reward.json` in the trial directory.

4. Compare `reward` with `oracle_reward` in `tasks/deliver-train-0189a7/certificates.json`. The two values are usually equal.

To run all exported tasks, use `-p harbor`.
To run a model, replace `-a oracle` with an agent and add `-m <model>`.
To calculate the turn credit, add `--ve RAILHEAD_CREDIT=1`.

Harbor uses the image that `task.toml` names.
It does not build the image.
The healthcheck runs `railhead-up <task_id>` until the world answers.

## 14. Build the Hugging Face dataset

The command `railhead hub` makes the dataset (module `railhead.hub`).
The `tasks` configuration has one row for each task.
The `trajectories` configuration has one row for each oracle log.

CAUTION: Export the Harbor tasks before you build the dataset (section 12). Each row contains the exported task directory. The command looks for `harbor/<task_id>` and for `harbor/<dataset>/<task_id>`. If a task is not in the Harbor directory, the command stops with an error.

1. Build the dataset. This step replays each oracle log:

   ```bash
   railhead hub build tasks harbor hf
   ```

2. Set `HF_TOKEN` to a Hugging Face token that has write access:

   ```bash
   export HF_TOKEN=<your token>
   ```

3. Push the dataset:

   ```bash
   railhead hub push hf
   ```

To add the verified games of an arena to the trajectories, use `railhead hub add-games hf <arena_dir> tasks/<task_id>`.

The default repository is `rachittshah/railhead`.

## 15. Environment variables

| Variable | Default | Description |
|---|---|---|
| `RAILHEAD_OPENTTD` | Search sequence in section 2 | The path of the engine binary |
| `RAILHEAD_SCRIPTS` | `src/railhead/scripts`, then `gamescript/` | The directory that contains `game/` and `ai/` |
| `RAILHEAD_TASKS` | `/opt/railhead/tasks`, then `tasks/` | The task catalog |
| `RAILHEAD_STATE` | `~/.railhead/state` | The state directory of the daemon |
| `RAILHEAD_TASK` | Not set | The task that `railhead up` and `rh` start |
| `RAILHEAD_CREDIT` | Not set | If set, the Harbor verifier calculates the turn credit |
| `RAILHEAD_BEND` | `bend` on the `PATH`, then `~/.bend/bin/bend` | The Bend 2 compiler that builds the Bend exchange |
| `RAILHEAD_BEND_EX` | `bend/build/waybill-ex` | The built Bend exchange binary that `railhead waybill-bend` runs |

The image sets `RAILHEAD_OPENTTD`, `RAILHEAD_SCRIPTS`, `RAILHEAD_TASKS`, and `RAILHEAD_STATE`.
Each Harbor task sets `RAILHEAD_TASK`.

## Record the LLM traces (OpenTelemetry)

Railhead has an OTLP/HTTP receiver that uses only the Python standard library.
It writes each export to a JSONL file.

1. Start the receiver:

   ```bash
   railhead otel serve --port 4318 --dir traces
   ```

2. Start a Claude Code player with telemetry. Set these variables in the environment of the process:

   ```bash
   export CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_LOGS_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp
   export OTEL_TRACES_EXPORTER=otlp CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/json OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
   export OTEL_LOG_USER_PROMPTS=1 OTEL_LOG_TOOL_DETAILS=1 OTEL_LOG_TOOL_CONTENT=1
   export OTEL_RESOURCE_ATTRIBUTES=player=<name>
   ```

   `OTEL_LOG_TOOL_CONTENT=1` records the full input and output of each tool call. `player` tags each record with the name of the player.

3. Start a Codex player with telemetry. Use configuration overrides on the command line:

   ```bash
   codex exec -c 'otel.exporter={otlp-http={endpoint="http://127.0.0.1:4318/v1/logs",protocol="json"}}' \
     -c 'otel.trace_exporter={otlp-http={endpoint="http://127.0.0.1:4318/v1/traces",protocol="json"}}' \
     -c otel.log_user_prompt=true -c otel.log_agent_responses=true "<prompt>"
   ```

   `otel.trace_exporter` sends the spans. `otel.log_agent_responses` records the text of each response of the model. These keys are in Codex 0.162 and later.

4. Show the requests, the tokens, and the cost for each model:

   ```bash
   railhead otel summary --dir traces
   ```

CAUTION: Inside a Docker container, `127.0.0.1` is the container. Use `http://host.docker.internal:4318`.

5. Make one trace bundle for each player of an arena:

   ```bash
   railhead trace bundle arena --otel traces
   ```

   The bundle of each player is in `traces/bundles/<arena>/<player>/`:

   | File | Contents |
   |---|---|
   | `llm.jsonl` | The OTel log events of the player, in time order |
   | `spans.jsonl` | The OTel spans of the player, in time order |
   | `transcript.jsonl` or `transcript.txt` | The output stream of `claude -p` or `codex exec` |
   | `actions.jsonl` | The action log that the verifier replays |
   | `reward.json` | The result of the verifier, if the game has a result |
   | `summary.json` | The requests, the tokens, the cost, the actions, and the result |

CAUTION: The traces contain the e-mail address and the account IDs of the user of the model. The bundle removes these values and the home path. Do not publish the `traces/` directory. Git ignores it.

## Run an arena

An arena puts several players on the same task.
Each player has its own daemon and its own state directory.
Refer to the flowchart in [DIAGRAMS.md, 7](DIAGRAMS.md#7-arena-traces-and-charts).

1. Start the OTel receiver:

   ```bash
   railhead otel serve --port 4318 --dir traces &
   ```

2. Start the players. Each argument is `claude:<model>`, `codex:<model>`, or `opencode:<model>`:

   ```bash
   railhead arena-run arena-dev-0100 arena claude:claude-opus-5-5 codex:gpt-6-astra
   ```

   The command starts one daemon for each player, and then `claude -p` or `codex exec` with the instruction of the arena.
   Each agent finds `rh` on its `PATH`, bound to its own daemon.
   The output of each agent is in `arena/<model>/agent.log`.
   The process ID of each agent is in `arena/<model>/agent.pid`.

3. Supervise the players. Use the same task, directory, and player arguments as in step 2:

   ```bash
   railhead arena-run --supervise arena-dev-0100 arena claude:claude-opus-5-5 codex:gpt-6-astra
   ```

   The command runs until all players are done. Run it in a different terminal, or in the background.
   When an agent stops because of a provider failure, the supervisor continues the same session of the agent.
   The time before it continues the session depends on the failure:

   | Failure | Time before the supervisor continues the session |
   |---|---|
   | Usage limit (Claude or Codex) with a reset time | Until 60 seconds after the reset time |
   | Usage limit or rate limit without a reset time | The `quota` steps of `BACKOFF` (30 minutes, then 1 hour) |
   | Server error, overload, or time-out | The `outage` steps of `BACKOFF` (1 minute to 30 minutes) |
   | Stream inactivity (opencode) | The `stall` steps of `BACKOFF` (30 seconds to 30 minutes) |

   The supervisor does not continue a player that submitted, or that stopped for a different reason.
   It continues each player a maximum of 6 times.

4. If the supervisor or the computer stopped (for example, after a crash or a restart), continue the players:

   ```bash
   railhead arena-run --resume arena-dev-0100 arena claude:claude-opus-5-5 codex:gpt-6-astra
   ```

   For each player that did not submit, the command does these steps:

   1. It starts the daemon of the player. The daemon replays `state/run/actions.jsonl` to restore the game.
   2. It writes a `=== resume after restart ... ===` line to `agent.log`.
   3. It continues the last session of the agent: `claude -p --resume <session>` or `codex exec resume <session>`.
      The session ID comes from `agent.log`.
      If `agent.log` has no session ID, the command starts a new agent with the instruction of the arena.
   4. It writes the new process ID to `agent.pid`.

   The command does not change a player that submitted, or a player whose agent still runs.
   Then do step 3 again to supervise the players.

5. Show the scoreboard:

   ```bash
   railhead arena arena
   ```

6. When a player stops, calculate its verified result:

   ```bash
   python -m railhead.verify tasks/arena-dev-0100 tasks/arena-dev-0100/start.sav \
     arena/claude-opus-5-5/state/run/actions.jsonl arena/claude-opus-5-5/verify
   ```

7. Write the results, the growth curves, and the vehicles of each transport mode to one file:

   ```bash
   railhead arena arena --export docs/data/arena2.json --task tasks/arena-dev-0100
   ```

   Use `--rename a=b,c=d` to change the player names in the file.

8. Make the charts. Each data file gives three charts, in a light and a dark version:

   ```bash
   railhead figures docs/data/arena2.json docs/data/arena1.json --out docs/img
   ```

   | Chart | Contents |
   |---|---|
   | `<name>-networth.svg` | The net worth after the run-off, for each player and for the two certified baselines |
   | `<name>-growth.svg` | The net worth of each player during the mandate, one panel for each player |
   | `<name>-fleet.svg` | The vehicles that each player bought, for each transport mode |

9. Make the route map of a player. The daemon of the player must run:

   ```bash
   railhead render arena/claude-opus-5-5/state docs/img/arena2-map-claude-opus-5-5.png --title "claude-opus-5-5"
   ```

   The engine draws the terrain with `screenshot minimap`. Railhead then draws one line for each leg of the vehicle orders. These steps only read the world. They do not change the action log.

The charts and the maps need matplotlib. Install it with `uv pip install -e ".[viz]"`.

## Watch a game

The viewer is a GUI client of OpenTTD 15.3 that joins as a spectator.
It does not change the world.

The viewer works only on macOS.
It reads the list of connected displays from macOS and selects one display:

1. If a display has "LG" in its name, the viewer uses that display.
2. If no display has "LG" in its name, the viewer uses the main display.

The window fills the lower half of the selected display.
To set the window position and size yourself, add `--bounds x,y,w,h`.
The values are in points, from the top-left corner of the main display.
The bounds must be inside one connected display. If they are not, the command stops with an error before it starts an engine.

After it places the window, the viewer reads the window position again. If the window is not on the selected display, the viewer closes the window and stops with an error.
Each call to `osascript` has a time limit of 10 seconds. If macOS does not reply in that time, the command stops with an error.

- To watch a live player, attach to its daemon:

  ```bash
  railhead view --attach arena/a/state
  ```

- To watch a recorded game, replay its action log:

  ```bash
  railhead view arena-dev-0005 --log arena/a/state/run/actions.jsonl --speed 1000
  ```

- To put the window at a known position, give the bounds:

  ```bash
  railhead view arena-dev-0005 --bounds 0,0,1280,800
  ```

## Build a ship route

This procedure builds a passenger ferry between two towns on one lake or sea.
It uses only player commands. The water oracle (`src/railhead/oracle/water.py`) does the same steps.
On `arena-dev-0100` the procedure needs 13 actions. Two ferries earn approximately £25,000 each year (`docs/MODES.md`).

1. Find water. Show the overview map:

   ```bash
   rh map x=0 y=0 w=512 h=512 step=8
   ```

   Each character is one tile out of 8 x 8 tiles. The `~` character is water.
2. Find two towns on the shore of the same water. Use `rh towns near_tile=X,Y radius=40`.
3. Find the dock sites near each town:

   ```bash
   rh map x=X y=Y w=40 h=30 layer=dock
   ```

   The `d` character shows a tile where a dock fits. The tile slopes down to two flat water tiles.
4. Examine a dock site with `rh tile tile=X,Y`.
   Make sure that the line `Dock:` shows `yes`, and that the station accepts `PASS`.
   The catchment radius of a dock is 5.
5. Build the two docks:

   ```bash
   rh water dock tile=A join_station=-1
   ```

   Do this at the dock site `A` of the first town and at the site `B` of the second town.
   The reply gives `water_tile`, `accepts`, and `supplies`.
   Ships stop on `water_tile`.
6. Build a ship depot near the first dock:

   ```bash
   rh water ship_depot tile=T toward_tile=T2
   ```

   The depot covers `tile` and the next tile in +x or +y. Both tiles must be flat open water (`~`).
   The argument `toward_tile` only sets the direction.
7. Find a ferry with `rh engines vtype=water cargo=0`. Use an engine with `carries` set to `yes`.
8. Buy the ferry, give it the orders, and start it:

   ```bash
   rh vehicle buy depot_tile=T engine=E cargo=PASS
   rh order append vehicle=V tile=A
   rh order append vehicle=V tile=B
   rh vehicle start vehicle=V
   ```

9. To add a ferry, use `rh vehicle clone depot_tile=T vehicle=V share_orders=true`. Then start it.

Ships cannot cross land. Ships also cannot sail up or down a sloped river tile (rapids). The `slope` layer of `rh map` shows these tiles as `1`.
If no flat water joins the two docks, the ferry does not arrive. Then build canals and locks, or choose another pair of towns.
In 1960 a ferry has a speed of 32 km/h. A short crossing earns more for each ship than a long voyage.

## Build a train route

This procedure builds one coal train between a coal mine and a power station.
It uses only player commands. The rail oracle (`src/railhead/oracle/rail.py`) does the same steps.
On `arena-dev-0100` the procedure needs 21 actions. The train earns approximately £47,000 each year (`docs/MODES.md`).

1. Find a coal mine and a power station 20 to 60 tiles apart:

   ```bash
   rh industries cargo=1 role=produces
   rh industries cargo=1 role=accepts
   ```

   In the temperate climate, `COAL` has the cargo id 1. Use `rh cargos` to find the ids.
2. Find a station site near each industry. The site must be three flat, clear tiles in a line.
   Make sure that the tile after each end of the platform is also clear.
3. Examine the catchment of each site:

   ```bash
   rh catchment tile=X,Y w=3 h=1 radius=4
   ```

   For a station on the y axis, use `w=1 h=3`.
   At the mine, `produces` must show `COAL`. At the power station, `accepts` must show `COAL` as accepted.
4. Build the two stations:

   ```bash
   rh rail station tile=X,Y axis=x platforms=1 length=3 join_station=-1
   ```

   The reply gives `accepts` and `supplies`. Make sure that they show `COAL`.
5. Build the track. Start on the tile after the platform end.
   - For each straight part, use `rh rail line from_tile=A to_tile=B`. The two tiles must have the same x or the same y.
   - At each turn, build one corner piece: `rh rail track tile=T track=P`.
   - The sides of a tile are `ne` (x-1), `sw` (x+1), `nw` (y-1), and `se` (y+1).
     The piece `P` names the two sides that the train uses: `nw_ne`, `sw_se`, `nw_sw`, or `ne_se`.
     For example, a train that comes from x-1 and goes to y+1 needs `ne_se`.
   - Put two or more straight tiles between two turns. OpenTTD does not let trains make a 90-degree turn.
6. Build the depot on the tile behind the other end of the first platform:

   ```bash
   rh rail depot tile=D front_tile=E
   ```

   `E` is the end tile of the platform. If the reply contains `hint`, no track joins the depot. Repair the front tile.
7. Find a locomotive and a wagon with `rh engines vtype=rail cargo=1`.
   Use a locomotive with `wagon` set to `no`, and a wagon with `carries` set to `yes`.
8. Buy the train in the depot:

   ```bash
   rh vehicle buy depot_tile=D engine=LOCO
   rh vehicle buy depot_tile=D engine=WAGON cargo=COAL
   rh vehicle attach vehicle=W train_vehicle=V
   ```

   Do the second and the third command one time for each wagon. Use four wagons for a platform of three tiles.
9. Give the orders and start the train:

   ```bash
   rh order append vehicle=V tile=<mine station> flags='["full_load_any"]'
   rh order append vehicle=V tile=<power station> flags='["unload","no_load"]'
   rh vehicle start vehicle=V
   ```

10. To examine the track, use `rh tile tile=X,Y`. The line `Rail pieces:` shows the pieces on the tile.

Use only one train on a single track.
For a second train, build a passing loop and signals (`rh rail signal`).

## Compare players, environment versions, and anchors

These operator tools have their own documents. Each document gives the full procedure and the results.

| Task | Command | Document |
|---|---|---|
| Calculate the differences between players on more than one map, with intervals | `railhead stats docs/data/seedgames.json` | [SEEDGAMES.md](SEEDGAMES.md) |
| Run community script AIs on a task. They give a ceiling for the models. | `railhead anchor tasks/arena-dev-0100 --ai AAAHogEx --seeds 3` | [ANCHORS.md](ANCHORS.md) |
| Make a video of the networks of an arena | `railhead timelapse <arena directory> --task tasks/arena-dev-0100 --out out/timelapse` | [TIMELAPSE.md](TIMELAPSE.md) |
| Compare two checkouts with the same models on the same tasks | `railhead ab plan experiments/pilot-water-rail/plan.json`, then `run`, `collect`, and `report` | [AB.md](AB.md) |
| Read what each transport mode earns, and what stopped the models | None | [MODES.md](MODES.md) |

`railhead ab` writes a `manifest.json` and an `events.jsonl` for each game.
The player `script:<path>` in `railhead arena-run` is a scripted player. Use it to test an experiment without a model.
