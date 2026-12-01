# Lifeline

A peer-to-peer emergency communication network with no fixed infrastructure: no cell tower, no SIM, no internet. Devices talk directly to each other and pass messages along. Messages are text and SOS beacons with coordinates. The protocol is called **Relay**. It floods signed messages with a time-to-live, suppresses duplicates, rate-limits senders, and keeps undelivered messages to hand on when a new neighbor appears (store-carry-forward).

Lifeline is a Computer Networks course project. The network is evaluated in an emulator (Mininet-WiFi), so no radio hardware is needed.

## What you need

| To do this | You need |
| --- | --- |
| Run the tests, build the analysis, open the dashboard replay | Linux, Python 3.11 or newer. No root. (The Python side should also work on macOS but is untested.) |
| Run the emulation (demo, scenarios, security runs) | Native Linux or a full VM (Ubuntu or Debian), root, and the `mac80211_hwsim` kernel module. WSL2 and ordinary containers do not have it. |

Python 3.11 is the minimum because the node configuration is read with `tomllib`.

## Install

```sh
git clone https://github.com/Furqan-2006/lifeline.git
cd lifeline
./install.sh
source venv/bin/activate
```

`install.sh` checks each dependency and installs only what is missing:

1. Python 3.11+ (with `apt` if the system has none), plus the `venv` and `pip` modules.
2. A virtual environment in `./venv` with `cryptography`, `matplotlib` and `pytest` from `requirements.txt`.
3. For the emulation: `git`, `iw`, the `mac80211_hwsim` kernel module (on Ubuntu it ships in `linux-modules-extra-<kernel>`), and Mininet-WiFi with wmediumd, built from source into `~/mininet-wifi`. This is the slow step, several minutes.
4. The test suite, to confirm the install works.

Run it as your normal user. It asks before any step that needs root (`--yes` skips the question). Useful options:

```sh
./install.sh --core-only      # Python side only: no root, no Mininet-WiFi
./install.sh --dry-run        # print what it would do, change nothing
./install.sh --no-test        # skip the final test run
./install.sh --help           # all options
```

The script exits with status 3 when the Python side is ready but the emulation is not (for example on WSL2). It prints the reason. Activate the venv in every new shell before running the commands below.

### Installing by hand

```sh
python3 -m venv --system-site-packages venv    # system site packages: Mininet-WiFi installs system-wide
source venv/bin/activate
pip install -r requirements.txt

# emulation only
git clone https://github.com/intrig-unicamp/mininet-wifi ~/mininet-wifi
cd ~/mininet-wifi && sudo PYTHON=/usr/bin/python3 util/install.sh -Wlnfv
```

The installer flags are: `-W` wireless dependencies, `-l` wmediumd, `-n` Mininet-WiFi dependencies, `-f` OpenFlow, `-v` Open vSwitch. Use the same interpreter for `PYTHON` that created the venv.

## Check that it works

```sh
python -m pytest -q          # 53 tests, a few seconds, no root, no Mininet-WiFi
```

Run it from the repository root. The tests use an in-memory network, so they do not need the emulator.

## Run the emulation

The emulation needs root, but root must still use the venv's Python, because `sudo` resets `PATH`. Use the venv interpreter explicitly:

```sh
sudo venv/bin/python -m emulation.demo run        # 12-node integration demo, about 5 minutes
venv/bin/python -m emulation.demo check           # PASS or FAIL for each demo, from the logs
```

The demo covers neighbor discovery, key discovery and an encrypted text over 6 hops with its ACK, SOS repeat and cancel, a text carried across a partition by a moving node, a forged message, and a replayed message. Its results from the last full run are in `docs/WP11_demo_results.txt`.

One seeded scenario at a time:

```sh
# no Mininet needed: writes the run directory and prints the node commands
python -m emulation.scenario_runner emulation/scenarios/smoke5.toml --dry-run

# real runs
sudo venv/bin/python -m emulation.scenario_runner emulation/scenarios/loss5.toml --variant relay --seed 1
sudo venv/bin/python -m emulation.scenario_runner emulation/scenarios/loss5.toml --variant baseline --seed 1
```

- **Scenarios:** `smoke5` (5 nodes, a quick check that a run starts, logs and stops), and `loss5`, `loss10`, `loss15` (the evaluation: 30 nodes in 1.2 km by 1.2 km, 24 handhelds and 6 relays, random-waypoint movement, 5, 10 and 15% receiver loss). An evaluation run takes about 15 minutes.
- **Variants:** `relay` is the full protocol. `baseline` is plain flooding with duplicate suppression only. `--seed N` changes the placement, movement and loss draws.
- **Output:** `runs/<scenario>_<variant>_s<seed>/` holds one event log per node (`n01.jsonl` and so on), `positions.jsonl`, `manifest.json`, `plan.json` and the configuration used. `--force` overwrites an existing run directory. `runs/` is ignored by git.

Security experiments (Relay variant, `loss10` scenario):

```sh
sudo venv/bin/python -m emulation.security_runs drop          --seed 1   # 10% of nodes never forward
sudo venv/bin/python -m emulation.security_runs flood         --seed 1   # one node floods 10 signed SOS per second
sudo venv/bin/python -m emulation.security_runs flood-nolimit --seed 1   # the same flood with rate limits off
```

If a run is interrupted, clear leftover virtual radios and namespaces with `sudo mn -c` before the next one.

## Analyse the results

These need no root and work on the archived runs in `results/` (each is a `.tar.xz`). Unpack the ones you want first:

```sh
mkdir -p runs
tar -xJf results/proposal_loss05_relay_s1.tar.xz    -C runs
tar -xJf results/proposal_loss05_baseline_s1.tar.xz -C runs

python -m analysis.metrics runs/proposal_loss05_relay_s1 runs/proposal_loss05_baseline_s1 \
       --csv-out summary.csv --json-out metrics.json
python -m analysis.plots   runs/proposal_loss05_relay_s1 runs/proposal_loss05_baseline_s1 --out-dir plots
python -m analysis.security runs/proposal_loss10_relay_s1 runs/proposal_loss10_drop_relay_s1   # needs those runs unpacked too
```

`analysis.metrics` prints the table (delivery ratio, median and 95th-percentile latency, overhead, hops over 1 km, SOS reach, busiest-node load) and can write it as CSV or JSON. Runs of the same scenario and variant are averaged. `analysis.plots` writes the charts as PNG files. The full evaluation summary is already in `results/evaluation_summary.csv` and `results/evaluation_metrics.json`.

### Dashboard (offline replay of one run)

```sh
./dashboard.sh --list                         # runs available in results/
./dashboard.sh                                # opens proposal_loss05_relay_s1 in your browser
./dashboard.sh proposal_loss15_baseline_s2    # any archived run
./dashboard.sh --no-open path/to/run_dir      # build only
```

It unpacks the archive under `runs/replay/` and builds a single self-contained HTML file that works offline. It needs the venv to be active (it imports `cryptography`). See `dashboard/README.md` for what the replay shows.

### Re-running the whole evaluation

`scripts/run_all.sh` runs the 18 evaluation runs and the 9 security runs, and skips any that are already finished with the current code. It expects two extra checkouts next to this one: `../Lifeline` at the tag `eval-freeze`, and `../Lifeline-security` with the security branch (override with `EVAL_DIR` and `SEC_DIR`). It takes several hours.

```sh
bash scripts/run_all.sh --list                                    # what is done and what is left
sudo env "PATH=$PATH" bash scripts/run_all.sh 2>&1 | tee ~/lifeline-runs.log
```

## Repository layout

```
lifeline/            the node: protocol/ (envelope, codec, crypto), runtime/ (clock, config, logging),
                     services/ (flood, neighbors, keys, text, sos, store, reoffer, trust, qr), transport/
emulation/           scenario runner, planner, demo, attacks, security runs, scenarios/*.toml
analysis/            metrics, plots, security tables
dashboard/           offline replay builder (see dashboard/README.md)
tests/               pytest suite
results/             archived runs and the evaluation summary
docs/                contracts, architecture, runtime guide, threat model, development plan, WP0 spike report
mininet-spike-test/  the WP0 emulator characterisation scripts and their results
scripts/             run_all.sh
```

Start with `docs/design_and_architecture.md` for the design, `docs/contracts.md` for the message format and log schema, and `docs/threat_model.md` for what is and is not defended.

## Troubleshooting

- **`ModuleNotFoundError: No module named 'lifeline'`:** run from the repository root, and do not use `python -I`, which drops the current directory from the import path.
- **`No module named 'cryptography'` under `sudo`:** `sudo python3` is the system Python. Use `sudo venv/bin/python ...`.
- **`ModuleNotFoundError: mn_wifi`:** Mininet-WiFi is not installed. Run `./install.sh`, or check that the venv was created with `--system-site-packages`.
- **`mac80211_hwsim` missing:** install `linux-modules-extra-$(uname -r)` on Ubuntu. On WSL2, containers and some cloud kernels the module does not exist, so use a native install or a full VM.
- **The Mininet-WiFi installer fails:** it builds from the current upstream source, and a package dropped from a new Ubuntu or Debian release can break it. Read the failing package in its output, install it by another route, and run `./install.sh` again. It resumes where it can.
- **`emulation.demo check` fails with `FileNotFoundError`:** run `sudo venv/bin/python -m emulation.demo run` first.
- **Emulation runs look wrong after a crash:** `sudo mn -c`, then rerun.

## Team

Furqan, Abdullah and Abu Bakar. See `LICENSE`: the code is proprietary and may be used only by the project collaborators.
