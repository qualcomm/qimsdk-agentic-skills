---
name: qimsdk-deploy
description: "Deploy, build, run, and retrieve QIM SDK GStreamer C apps, gst-launch pipelines, QIM SDK C++ apps, and Python qimsdk apps through family-specific backends for upstream QLI and downstream LE; also cross-compiles and installs upstream IMSDK qtimlpostprocess post-process modules. Reuses Modes A/B/C/P/D while keeping SSH/SDK and ADB/Yocto execution isolated. Mode M cross-compiles an imsdk-postproc module artifact to aarch64, installs it on a QLI device over SSH, and verifies it registers in gst-inspect-1.0 qtimlpostprocess's module enum; triggers include 'cross-compile the postprocess module', 'build the module for aarch64', 'install the module on the device', 'is my module registered', and 'gst-inspect does not list my module'. Returns structured results for eval scoring."
---

# QIM SDK Deploy Skill

## Step 0 — Resolve The SP Family First

Resolve whether the target is an **upstream (QLI)** platform or a
**downstream (LE / Yocto)** software product before reading any config.

1. If the caller declared a family, use it.
2. Otherwise resolve from workspace evidence using `references/sp-profiles.md`.
3. If it cannot be resolved, ask.

## Shared Mode Contract

Mode identifies the artifact and build intent; family selects its backend.
Keep these meanings stable across both families:

| Mode | Artifact intent |
|---|---|
| A | `pipeline.sh` containing a `gst-launch-1.0` pipeline; no build |
| B | Ubuntu on-device build of a GStreamer C sample app |
| C | Host/workspace build of a GStreamer C sample app |
| P | Python `qimsdk` app; no build |
| D | Host/workspace build of a QIM SDK C++ app |

Do not rename a mode because its transport or build implementation differs.
Do not reinterpret Mode B as a downstream Yocto build; Mode C already carries
the host/workspace-build intent.

## Select The Family Backend

### Downstream backend

For `family=downstream`, read all of the following and use them as the complete
deploy route:

- `references/workspace-contract.md`
- `references/deploy-mode-contract.json`
- `references/deploy-modes.md`

The downstream backend and all of its bundled contracts are owned by this
skill. It uses the
caller's complete existing LE/Yocto workspace and ADB target; it does not
redirect to another skill and does not adapt the SSH scripts below.

Never read upstream `configs/.env`, request SSH credentials, call
`references/preflight_check.py` or `references/deploy_mode_*.py`, download an
SDK, run `apt source`, or clone a project for a downstream invocation. After
selecting this backend, follow `deploy-modes.md` and do not continue into the
upstream section below.

A downstream-only caller may invoke `qimsdk-gstreamer-app-builder` with
`family=downstream` for command construction. That call terminates in the
downstream command interface and does not implicitly invoke this deploy skill.

### Upstream backend

For `family=upstream`, continue below. The remaining sections are the existing
QLI/Ubuntu implementation and use SSH, paramiko, upstream SDKs, and
`configs/.env`. They have no dependency on downstream-only callers or their
ADB/Yocto workflows.

## Upstream Operating Principle — Fail Fast, Don't Fix

When anything goes wrong — a missing password, a failed SSH connection, a path that doesn't exist, a missing config field — **stop immediately and report the exact error to the user**. Do not attempt workarounds, retries, alternative paths, or recovery steps unless explicitly documented in this skill. The user is responsible for fixing environment and configuration issues. Once fixed, they re-invoke the skill.

This keeps the skill predictable and token-efficient. Silent fallbacks hide real problems.

---

## Upstream Backend Rules — No Exceptions

These rules apply only after `family=upstream` has been selected. They override
any instinct to "be helpful by trying something else" for every upstream mode
and step.

1. **NEVER improvise.** Run the reference scripts exactly as documented. Do not write ad-hoc commands to work around a failure.

2. **STOP on any failure.** Report the exact error message. Do not try an alternative path. The correct response to failure is: show the error, name the script/step that failed, and stop. "Let me try X instead" is NEVER the correct response.

3. **Know the mode and artifact path before doing anything — and ASK ONCE, batching everything.** First read the user's message and take any mode or artifact path they already gave — never re-ask for something you already have. You must know (a) Mode A / B / C / P / D / M and (b) the artifact path before you read `.env`, run preflight, or check anything. If anything is still missing — mode, artifact, *or* any config keys — ask for ALL of it in a **single message**; never ask one question per turn (each turn is a slow model + user round-trip and is the single biggest time cost in this skill). If `configs/.env` is missing or incomplete for that mode, include the full fill-in block (see the config wizard) in that same message. For Mode C, also fold the "remote Linux workstation or WSL?" question into this first message. Never trickle questions. (The one documented exception: the Mode C **WSL SSH bring-up** — starting sshd, copying the key, verifying `sudo` — stays stepwise because each command gates the next.)

4. **NEVER proceed to deploy without a passing preflight for the current mode and current `.env`.** Re-read `configs/.env` from disk immediately before every preflight and every deploy — never reuse values remembered from earlier in the conversation, and never pass device credentials as command-line flags (let the script read the file, so a mid-session edit always takes effect). If preflight has not been run: run it first. If deploying a different mode than preflight was last run for: re-run preflight for the current mode.

5. **NEVER commit anything.** Leave git completely to the user.

6. **NEVER hardcode credentials.** All credentials come from `configs/.env`.

7. **NEVER skip the config wizard.** If `configs/.env` is incomplete, the wizard runs before anything else, every time.

8. **NEVER install, fix, or modify anything on the device or linux workstation during a deploy or eval run.** When a pipeline, build, or device error occurs, show the exact error output and stop — do not attempt to fix it. Exception: preflight and SSH connection setup (host key, key copy, config wizard) — these are one-time setup steps the skill guides the user through so they can get connected.

9. **NEVER run two deploys in parallel if they compete for an exclusive hardware resource.** The device has one of each piece of hardware — two pipelines sharing the same resource will fail or corrupt each other's output. Camera pipelines (e.g. ISP camera, USB camera) are the most common case and must always run sequentially. When in doubt, run sequentially.

10. **NEVER ask the user to "press Enter" or "click" anything.** This skill runs through a chat interface — the user answers by typing. Every prompt must end with a concrete question expecting a typed reply, never a keypress or button action.

---

## Upstream Deploy Flow

The skill always deploys. Preflight runs automatically before every deploy — the user never needs to ask for it explicitly. The two steps the skill runs internally are:

### Step A — preflight (automatic, before every deploy)

All deploy scripts live in the `references/` folder next to this SKILL.md file. Use whichever path this file was loaded from — do not hardcode a path. For example, if this SKILL.md is at `.claude/skills/qimsdk-deploy/SKILL.md`, the scripts are at `.claude/skills/qimsdk-deploy/references/`.

```bash
python <skill-references-dir>/preflight_check.py \
    --mode <A|B|C|P|D|M> \
    [--artifact-path <path>]
```

Checks: Python env, PuTTY tools, credentials, TCP reachability, SSH login, device OS confirmation,
mode-specific tool/path checks (cmake, make, sudo, timeout, source tree, output dir, cam-server),
for Mode C/D: workstation SSH, SDK validation, disk space, and for Mode M: the local aarch64
cross-toolchain plus the device-side module prerequisites.

**Always run preflight before the first deploy and whenever the device or environment changes.**
Credentials are read from `configs/.env` — see below.

**Batch/eval fast path (opt-in, off by default).** When deploying many artifacts in one session
against the *same* mode and `configs/.env`, pass `--fast` (or set
`QIMSDK_DEPLOY_FAST_PREFLIGHT=1`). The first preflight runs in full and, on a clean pass, records a
short-lived marker (default TTL 300s, `QIMSDK_DEPLOY_FAST_PREFLIGHT_TTL`); subsequent `--fast`
preflights for the same mode+config inside the TTL are skipped instead of re-running the full
handshake suite. This does not violate "never deploy without a passing preflight" — it only skips
when a full preflight for the *current* mode and `.env` passed moments ago, and the deploy script
still opens its own connection and fails fast if the device went away. Leave it OFF for interactive
single deploys; the full preflight then runs every time as before.

**What preflight checks per mode — and what to do if it fails:**

Mode A requires on device:
- `timeout` command
- `gst-launch-1.0` installed
- Output directory writable
- All input files and model/label paths from `pipeline.sh` present on device

Mode B requires on device:
- `cmake` installed
- `make` installed
- `sudo` access for the device user
- `timeout` command
- Internet access (for `apt-get source` on first deploy if workspace not yet provisioned)
- `SOURCE_ROOT` in `.env` is optional — auto-discovered via glob if not set

Note: Mode B deploy auto-provisions the workspace from scratch (apt setup, cmake configure, build)
if `SOURCE_ROOT` does not exist. Preflight reports the current workspace state as informational;
it does NOT fail if cmake has not been run or the source tree is absent.

Mode C requires on linux workstation:
- SSH key auth to linux workstation
- ~8GB free disk on local (non-NFS) filesystem (for SDK + repo + build artifacts)

Note: Mode C deploy auto-provisions the workspace from scratch (SDK download+install, git clone,
cmake configure, host-build) if not already set up. The SDK zip
(`x86-qli-2.1.1-standardsdk.zip` for x86_64 hosts) is downloaded from codelinaro.org if absent.
If the download fails (network blocked), place the zip manually at
`{LINUX_WORKSTATION_BUILD_DIR}/x86-qli-2.1.1-standardsdk.zip` and re-run.

Mode P requires on device:
- `python3` installed
- `qimsdk` Python package installed (`from qimsdk import Pipeline` must work)
- `timeout` command
- Wayland compositor running (for waylanksink pipelines)

Note: Mode P is **fail-fast only** — if `qimsdk` is not installed, preflight fails with a clear
message. There is no auto-install. The user must install the QIM SDK Python package on the device
before deploying. Unlike Modes B/C/D, Mode P does no workspace provisioning.

Mode D requires on the Linux/WSL workstation:
- SSH key or password auth to the workstation
- ~5GB free disk on local (non-NFS) filesystem (for the Yocto SDK)

Mode D requires on device:
- `libqimsdk-app-builder.so` runtime library present (WARN only) — a Mode D binary dynamically links it;
  if preflight WARNs it's missing, install the C++ IMSDK runtime on the device before deploying
  or the binary will fail to start.

Note: Mode D deploy auto-provisions the Yocto SDK (unzip + run the installer into
`{LINUX_WORKSTATION_BUILD_DIR}/qcom-sdk`) if not already installed, then builds each app
**standalone** (out of tree) against the installed SDK's target sysroot — no shared source tree
is cloned or mutated, unlike Mode C. Workstation arch (x86_64 or aarch64) is auto-detected,
same as Mode C. See "Mode D — C++ Standalone Host Build" below.

Mode M requires on **this** Linux/WSL host (not a workstation — the build is local):
- `aarch64-linux-gnu-g++` / `aarch64-linux-gnu-gcc`, `cmake` ≥ 3.8.2, `make`, binutils
  (`nm`, `objdump`, `readelf`, `file`) — one apt line, see the Mode M section
- `qti-ml-post-process.h` resolvable (artifact `include/`, `$IMSDK_MODULES_INCLUDE_DIR`, or a
  plugin checkout) — it is in **no** SDK sysroot
- `--artifact-path` is **required** for Mode M preflight: the toolchain and header checks are
  artifact-relative, so there is nothing meaningful to verify without one

Mode M requires on device:
- `DEVICE_USER` is **root** — QLI images ship without `sudo`, so no other account can write
  the module directory. This is a hard FAIL, not a warning.
- `qtimlpostprocess` present (`gst-inspect-1.0 qtimlpostprocess`). If the image has only the
  older split plugin family (`qtimlvdetection`, `qtimlvclassification`, …), a
  `qtimlpostprocess` module cannot load there at all — a different module contract, not a
  deployment problem.
- `DEVICE_MODELS_DIR` / `DEVICE_LABELS_DIR` creatable and writable
- `strings`, `ldd`, `df` — WARN only. Absence degrades a diagnostic, never the install:
  no `strings` → the module directory falls back to the default path and the result says it
  was *assumed*; no `ldd` → the dependency check is reported unavailable; no `df` → the
  free-space warning is skipped.

Note: Mode M is the one mode with **no Windows-host requirement** — preflight skips that check
for it, because the cross-compile runs natively on this Linux/WSL box.

**Preflight failure means deploy will fail.** Every [FAIL] in preflight output must be resolved before running deploy. Do not proceed with deploy if preflight exits non-zero.

### Step B — deploy

All scripts are in `references/` next to this SKILL.md — use the same path used for preflight above.

```bash
# Mode A (gst-launch)
python <skill-references-dir>/deploy_mode_a.py \
    --artifact-path <path/to/artifact> \
    [--output-dir outputs/deploy]

# Mode B (Ubuntu on-device C app build)
python <skill-references-dir>/deploy_mode_b.py \
    --artifact-path <path/to/artifact> \
    [--output-dir outputs/deploy]

# Mode C (host build on linux workstation)
python <skill-references-dir>/deploy_mode_c.py \
    --artifact-path <path/to/artifact> \
    [--output-dir outputs/deploy]

# Mode P (Python qimsdk app — main.py, or legacy app.py)
python <skill-references-dir>/deploy_mode_p.py \
    --artifact-path <path/to/artifact> \
    [--output-dir outputs/deploy]

# Mode D (host build on Linux/WSL workstation — cpp-app-builder C++ SDK app)
python <skill-references-dir>/deploy_mode_d.py \
    --artifact-path <path/to/artifact> \
    [--output-dir outputs/deploy]

# Mode M (post-process module — local cross-compile, then install + verify)
python <skill-references-dir>/deploy_mode_m.py \
    --artifact-path <path/to/artifact> \
    [--output-dir outputs/deploy] [--force] [--dry-run]
```

Each script reads credentials from `configs/.env` (same as preflight). Mode M takes the same
`--artifact-path` / `--output-dir` flags as every other mode; its extra flags are listed in the
[Mode M](#mode-m--post-process-module-build--install) section.

---

## Before You Start — `configs/.env`

**`configs/.env` is the single source of truth for all credentials and device connection details.** It is read fresh on EVERY invocation — no values are carried between sessions or conversation turns. Every mode reads it, Mode M included.

This file is gitignored and never committed. Create it once from the sample — `cp configs/.env.sample configs/.env` — then fill in your values. Both preflight and deploy scripts read it automatically.

### If `configs/.env` is missing or incomplete — run the config wizard

When `configs/.env` does not exist, or when required keys for the selected mode are missing, run the **config wizard** before doing anything else. **Collect every value in ONE round-trip — never ask key-by-key.** Asking one question per turn is the single biggest time cost in this skill (each turn is a slow model + user round-trip); one fill-in block the user pastes back once replaces 5–10 of them.

1. **Mode is already known from Step 0** — only ask for the keys that mode needs (see the per-mode tables below).
2. **Ask for everything in ONE message, split into two clearly separated, line-by-line groups so the user isn't overwhelmed — required first, optional (with defaults) second.**
   - **Required** = only what the mode genuinely needs with no default: `DEVICE_IP`, `DEVICE_USER`, and **authentication — exactly ONE of `DEVICE_KEY` *or* `DEVICE_PASSWORD`** (key preferred). For Mode C/D, add the required workstation connection keys (`LINUX_WORKSTATION_HOST`, `LINUX_WORKSTATION_USER`, `LINUX_WORKSTATION_BUILD_DIR`, and one of `LINUX_WORKSTATION_KEY`/`LINUX_WORKSTATION_PASSWORD`).
   - **Optional (defaults shown)** = keys that already work without any input. List them under a separator, each **commented out** with its default value and a one-line note, and tell the user plainly: *"these already work as-is — only change a line if you want a non-default (delete its leading `#` and set the value)."* Covers `DEPLOY_OUTPUT_DIR` (default `outputs/deploy`), `HOST_KEY` (auto-detected by preflight on first run), Mode B `SOURCE_ROOT` (auto-discovered), and for Mode C/D `LINUX_WORKSTATION_PORT` (default `22`) plus the `*_SDK_PATH`/`*_IMSDK_PATH` paths (auto-downloaded/cloned). **Never ask for an optional key as a separate question.**

   Example shape for Mode A:

   > Copy the block below into your reply, type your value after each `=` in the REQUIRED section, and send it back to me here in chat. The OPTIONAL lines already work as-is — only touch one if you want a non-default (delete its leading `#` and set a value). The `#` hints are just for you — I'll strip them.
   > ```
   > # ---- REQUIRED — type your value after each = ----
   > DEVICE_IP=            # device IP — run `ip addr` on the device, e.g. 192.168.1.100
   > DEVICE_USER=          # ssh user — `ubuntu` (Ubuntu) or `root` (QLI)
   >
   > # Authentication — provide ONE of the next two (key preferred):
   > DEVICE_KEY=           # path to your ssh private key, e.g. C:/Users/<you>/.ssh/id_ed25519_qimsdk
   > DEVICE_PASSWORD=      # ssh password — only if you have no key
   >
   > # ---- OPTIONAL (defaults shown — change one only if needed: delete the # and set a value) ----
   > # DEPLOY_OUTPUT_DIR=outputs/deploy   # where pulled logs/output are saved
   > # HOST_KEY=                          # auto-detected; preflight prints the right value on first run
   > ```
   - **End with a concrete request for a typed answer.** Never tell the user to "press Enter", "hit return", or "click" anything — this is a chat interface where the user replies with text; there is no keypress or button to trigger.
   - Handhold only on request: if the user leaves a value blank or asks about a specific key, explain that one key then. Do not pre-explain every key across multiple turns.
3. Write the returned values to `configs/.env` as clean `KEY=value` lines. **Put any comments on their own line — never inline after a value:** the loader treats everything after the first `=` as the value, so `DEVICE_IP=192.168.1.100  # note` would store the note as part of the IP. Strip the `#` hints out of the pasted block before writing. **Only write keys the user actually gave a value for** — omit any optional key they left commented out or blank (the script applies its default); never write an empty `KEY=`.
4. Tell the user: "Config saved to `configs/.env`. Running preflight for Mode <X> now."
5. Proceed to preflight — do not skip it.

**One exception stays stepwise:** the Mode C / WSL SSH bring-up below (starting `sshd`, copying the key, passwordless `sudo`) is real commands the user must run and verify, not just values — keep that interactive. Only the *value collection* is one-shot.

**Mode C wizard — you need this answer before you know which `LINUX_WORKSTATION_*` keys to collect, so include it in your first message (the one that also covers mode/artifact per Rule 3), not as a separate later turn:**

> "For Mode C, I need a Linux x86_64 machine to run the host build. Two options:
> - **Remote Linux workstation** — a Linux machine on the network (e.g. `hu-gaurmeht-lv`)
> - **WSL (Windows Subsystem for Linux)** — Ubuntu running locally on this Windows machine
>
> Which are you using?"

**If they answer WSL:**
1. Ask first: "What is your WSL username? Run `whoami` inside your WSL terminal and tell me the output."

2. Once you have the username, tell them: "Before I can connect, WSL needs its SSH server running. Run these inside your WSL terminal (Ubuntu app):
   ```bash
   sudo service ssh start
   sudo service ssh status
   ```
   It should say `active (running)`. Keep the WSL window open (minimize it — don't exit).

   Also confirm passwordless sudo is configured (needed for auto-installing build tools):
   ```bash
   sudo whoami
   ```
   It should print `root` without a password prompt. If it asks for a password, run (replace `<wsl-username>` with the username you just told me):
   ```bash
   echo "<wsl-username> ALL=(ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/<wsl-username>
   ```
   Let me know once SSH is running and sudo is passwordless."

3. Ask for port: "What port is WSL SSH on? Run inside WSL: `grep -E '^Port' /etc/ssh/sshd_config 2>/dev/null || echo '22'`"

3. Verify connectivity from PowerShell — tell the user to run:
   ```powershell
   ssh -p <port> <wsl-username>@localhost "echo connected"
   ```
   If it asks for a password that's fine (key not copied yet). If connection is refused, sshd isn't running — go back to step 1.

4. Copy the SSH key to WSL. Tell the user to run in PowerShell:
   ```powershell
   Get-Content "$HOME\.ssh\id_ed25519_qimsdk.pub" | ssh -p <port> <wsl-username>@localhost "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && chmod 700 ~/.ssh"
   ```
   Enter WSL password when prompted. No output = success. Then verify key auth works:
   ```powershell
   ssh -p <port> -i "$HOME\.ssh\id_ed25519_qimsdk" <wsl-username>@localhost "echo connected"
   ```
   Should print `connected` with no password prompt.

5. Ask for build dir: "Where should build files go in WSL? Pick a path on WSL local disk with ~10GB free, e.g. `/home/<wsl-username>/qimsdk-build`"

6. Write to `configs/.env`:
   - `LINUX_WORKSTATION_HOST=localhost`
   - `LINUX_WORKSTATION_USER=<wsl-username>`
   - `LINUX_WORKSTATION_PORT=<port>`
   - `LINUX_WORKSTATION_KEY=C:/Users/<windows-username>/.ssh/id_ed25519_qimsdk`
   - `LINUX_WORKSTATION_BUILD_DIR=<chosen-path>`

**If they answer remote Linux workstation:**
- Collect **all** the `LINUX_WORKSTATION_*` keys in ONE fill-in block (the same one-shot style as every other mode — **never one at a time**), using the Mode C keys table below.



**`configs/.env` is the right place for ALL config** including Mode C linux workstation details. The file is gitignored and never committed. It persists across sessions so you don't have to re-enter values every time.

### Keys required per mode

**Mode A — gst-launch** (required: `DEVICE_IP`, `DEVICE_USER`, and one of `DEVICE_KEY`/`DEVICE_PASSWORD`; `HOST_KEY` and `DEPLOY_OUTPUT_DIR` are optional with defaults):
| Key | What it is | How to find it | Example |
|-----|-----------|---------------|---------|
| `DEVICE_IP` | IP of the target device | `ip addr` on device, or router DHCP | `192.168.1.100` |
| `DEVICE_USER` | SSH login username | `ubuntu` (Ubuntu) or `root` (QLI) | `ubuntu` |
| `DEVICE_KEY` | SSH private key path (preferred) | Check existing keys: `Get-ChildItem $HOME\.ssh\*.pub` in PowerShell. If `id_ed25519_qimsdk.pub` exists, use `C:/Users/<you>/.ssh/id_ed25519_qimsdk`. Otherwise generate: `ssh-keygen -t ed25519 -C "qimsdk-deploy" -f "$HOME\.ssh\id_ed25519_qimsdk"` | `C:/Users/<you>/.ssh/id_ed25519_qimsdk` |
| `DEVICE_PASSWORD` | SSH password (fallback if no key) | Device administrator | `<password>` |
| `HOST_KEY` | SSH host key fingerprint | **Preferred: leave blank and run preflight — it prints the fingerprint automatically.** If you need it before preflight: `ssh <DEVICE_USER>@<DEVICE_IP> "for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf \$f 2>/dev/null; done"` — pick ed25519 if present, else ecdsa. | `SHA256:...` |
| `DEPLOY_OUTPUT_DIR` | Local folder for logs and output | Default is fine | `outputs/deploy` |

> Set either `DEVICE_KEY` or `DEVICE_PASSWORD` (or both — key is tried first). If neither is set, preflight fails with instructions to see `ssh-setup.md`.

**Mode B — adds:**
| Key | What it is | How to find it | Example |
|-----|-----------|---------------|---------|
| `SOURCE_ROOT` | QIMSDK source tree path on device | SSH in, `ls ~ \| grep gst-plugins` | `/home/ubuntu/Downloads/qimsdk_samples/gst-plugins-qti-oss-<version>` |

**Mode C — adds (instead of SOURCE_ROOT):**
| Key | What it is | How to find it | Example |
|-----|-----------|---------------|---------|
| `LINUX_WORKSTATION_HOST` | Linux host-build workstation hostname/IP (x86_64 or aarch64 — arch auto-detected) | Remote machine: `hostname` on the machine. WSL: `localhost` | `my-linux-workstation` or `localhost` (WSL) |
| `LINUX_WORKSTATION_USER` | SSH username on linux workstation | `whoami` on the machine | `myusername` |
| `LINUX_WORKSTATION_PASSWORD` | SSH password (used when key not set) | Your login password | `mypassword` |
| `LINUX_WORKSTATION_KEY` | SSH private key path for linux workstation (optional if LINUX_WORKSTATION_PASSWORD set) | Check existing keys: `Get-ChildItem $HOME\.ssh\*.pub` in PowerShell. If `id_ed25519_qimsdk.pub` exists, use `C:/Users/<you>/.ssh/id_ed25519_qimsdk`. Otherwise generate: `ssh-keygen -t ed25519 -C "qimsdk-deploy" -f "$HOME\.ssh\id_ed25519_qimsdk"` | `C:/Users/<you>/.ssh/id_ed25519_qimsdk` |
| `LINUX_WORKSTATION_BUILD_DIR` | Working directory on linux workstation (local disk, not NFS) | Pick a path on local disk with ~10GB free | `/home/myusername/qimsdk-build` |
| `LINUX_WORKSTATION_PORT` | SSH port on the linux workstation | Standard Linux: use `22`. If you're not sure or using WSL, run on the machine: `grep -E '^Port' /etc/ssh/sshd_config 2>/dev/null \|\| echo "22"` | `22` |

> SDK install and repo clone are auto-provisioned on first deploy if not already present.
> If internet is blocked, place the SDK zip at `{LINUX_WORKSTATION_BUILD_DIR}/sdk.zip` (simplest) or use the arch-specific name: `x86-qli-2.1.1-standardsdk.zip` (x86_64) or `arm-qli-2.1.1-standardsdk.zip` (aarch64/WSL on ARM). The script checks for all three.

All Mode C keys above are required. Preflight exits immediately with `[FAIL]` if any are missing.

**Mode C — optional, bring-your-own SDK/repo:**
| Key | What it is | Example |
|-----|-----------|---------|
| `LINUX_WORKSTATION_SDK_PATH` | Absolute path **on the workstation** to an SDK installer — a `.zip` (unzipped automatically to find the installer inside) or a `.sh` (already extracted, run directly). Only consulted when the SDK is not yet installed; ignored otherwise. If not set, falls back to the existing zip-lookup + codelinaro.org download. | `/local/mnt/sdk/x86-qli-2.1.1-standardsdk.zip` or `/home/user/sdk-installer.sh` |
| `LINUX_WORKSTATION_IMSDK_PATH` | Absolute path **on the workstation** to an already-cloned `qimsdk` repo. When set, this path is used directly and the git clone step is skipped entirely. If the path is set but `CMakeLists.txt` is not found there, deploy fails with a clear message — it never silently falls back to cloning a fresh copy. If not set, falls back to cloning from GitHub into `{LINUX_WORKSTATION_BUILD_DIR}/qimsdk`. | `/local/mnt/repos/qimsdk` |

**These SDK / repo paths are OPTIONAL — put them as commented optional lines in the one-shot block above, never as separate questions.** Add:
```
# LINUX_WORKSTATION_SDK_PATH=    # path to an SDK installer (.zip/.sh) on the workstation — auto-downloads if unset
# LINUX_WORKSTATION_IMSDK_PATH=  # path to an already-cloned qimsdk repo on the workstation — clones automatically if unset
```
The user uncomments and fills one only if they already have it; otherwise both are provisioned automatically on first deploy.

**Mode D — adds (same LINUX_WORKSTATION_* keys as Mode C, no new required keys):**

Mode D reuses every `LINUX_WORKSTATION_HOST/USER/KEY/PASSWORD/PORT/BUILD_DIR` key above — it targets
the same class of Linux workstation as Mode C (x86_64 or aarch64 — arch is auto-detected), just
with a different SDK (the Yocto standard SDK, not qimsdk). Optional additions:

| Key | What it is | How to find it | Example |
|-----|-----------|---------------|---------|
| `LINUX_WORKSTATION_SDK_URL` | Source for the Yocto SDK zip (installer .sh inside) | A `file://` path to a network share, or an `http(s)://` URL | `file:///mnt/share/x86-qli-2.1.1-standardsdk.zip` |
| `LINUX_WORKSTATION_SDK_PATH` | Absolute path **on the workstation** to a Yocto SDK installer already present — a `.zip` (unzipped automatically to find the `.sh` installer inside) or a `.sh` (already extracted, run directly). Takes precedence over the build-dir zip lookup and `LINUX_WORKSTATION_SDK_URL`. Only consulted when the SDK is not yet installed; ignored otherwise. **Same key as Mode C** — set once, works for both modes. | `/local/mnt/sdk/x86-qli-2.1.1-standardsdk.zip` or `/local/mnt/sdk/installer.sh` |

> If a `qcom-yocto-sdk*.zip`, `sdk.zip`, or the arch-specific zip name (see below) is already
> present in `LINUX_WORKSTATION_BUILD_DIR`, neither `LINUX_WORKSTATION_SDK_PATH` nor
> `LINUX_WORKSTATION_SDK_URL` is needed — deploy uses the local zip. The SDK is installed once into
> `{LINUX_WORKSTATION_BUILD_DIR}/qcom-sdk` and reused for every app. SDK source precedence:
> `LINUX_WORKSTATION_SDK_PATH` → build-dir zip → `LINUX_WORKSTATION_SDK_URL` → default Artifactory
> zip for the detected workstation arch (via `uname -m`, same as Mode C):
> `https://artifacts.codelinaro.org/artifactory/qli-ci/flashable-binaries/meta-qcom/qcom-distro/qcom-armv8a/x86-qli-2.1.1-standardsdk.zip`
> (x86_64) or
> `https://artifacts.codelinaro.org/artifactory/qli-ci/flashable-binaries/meta-qcom/qcom-distro/qcom-armv8a/arm-qli-2.1.1-standardsdk.zip`
> (aarch64).

**The Yocto SDK path is OPTIONAL — put it as a commented optional line in the one-shot block, not a separate question.** Add:
```
# LINUX_WORKSTATION_SDK_PATH=   # path to a Yocto SDK installer (.zip/.sh) on the workstation
```
If unset, deploy detects the workstation arch (`uname -m`) and downloads the matching default Yocto SDK zip (`x86-qli-2.1.1-standardsdk.zip` for x86_64 or `arm-qli-2.1.1-standardsdk.zip` for aarch64) from the Artifactory URL on first deploy. Only set `LINUX_WORKSTATION_SDK_URL` (also optional/commented) to override the source with a `file://` or `http(s)://` URL. (Mode D has no repo-clone step, so there is no `IMSDK_PATH`.)

**Mode P — same as Mode A (no extra keys needed):**

Mode P uses the same device credentials as Mode A. No additional keys required — just `DEVICE_IP`, `DEVICE_USER`, `DEVICE_KEY`/`DEVICE_PASSWORD`, `HOST_KEY`, `DEPLOY_OUTPUT_DIR`. Never ask for `SOURCE_ROOT` or `LINUX_WORKSTATION_*` for Mode P. Artifact entry point is `main.py` (legacy `app.py` also accepted).

**Mode M — same as Mode A, plus two optional keys:**

Mode M uses the same device credentials as Mode A, with one hard constraint and two optional
additions. Never ask for `SOURCE_ROOT` or `LINUX_WORKSTATION_*` for Mode M — the build is
local, there is no workstation.

| Key | What it is | How to find it | Example |
|-----|-----------|---------------|---------|
| `DEVICE_USER` | **Must be `root`** for Mode M — QLI images ship without `sudo`, so no other account can write the module directory | `root` on QLI 2.0 | `root` |
| `DEVICE_MODELS_DIR` | Optional. Where the model file is pushed | Default is fine | `/root/models` |
| `DEVICE_LABELS_DIR` | Optional. Where labels/settings are pushed | Default is fine | `/root/labels` |

> `HOST_KEY` is optional for Mode M and means strict pinning when set: a mismatch aborts the
> connect. Leave it unset on a device you reflash often — the fingerprint changes every time,
> and Mode M never touches `~/.ssh/known_hosts`, so there is no stale entry to clear either
> way. `DEVICE_HOST_KEY` is accepted as an alias so an older Mode M config keeps working.

**During the Mode M wizard**, ask only the Mode A keys, then confirm `DEVICE_USER=root`. Do
not ask for the models/labels dirs unless the user raises a non-default device layout.

### Full example — copy this and fill in your values

```bash
# configs/.env
# ─────────────────────────────────────────────────────────────────────────────
# Required for all modes
# ─────────────────────────────────────────────────────────────────────────────

DEVICE_IP=<device-ip>
# Why: The SSH target. Used by preflight and deploy to connect to the device.

DEVICE_USER=ubuntu
# Why: SSH login user. Usually 'ubuntu' on Ubuntu devices, 'root' on QLI 2.0.

DEVICE_PASSWORD=<password>
# Why: SSH password. Never put this on the command line or in a YAML config.
#      Set DEVICE_PASSWORD here; the scripts read it via os.environ.

HOST_KEY=SHA256:cKvXMnoKhO6g+fnn17WzmrpnfSSXW+MwzwFNiUu/gC4
# Why: Prevents connecting to the wrong device.
#      If you don't have it, run preflight without HOST_KEY first — the script
#      will show you the actual fingerprint and tell you to save it here.

DEPLOY_OUTPUT_DIR=outputs/deploy
# Why: Where deploy scripts save per-artifact logs and pulled output files.

# ─────────────────────────────────────────────────────────────────────────────
# Mode B only (Ubuntu on-device build)
# ─────────────────────────────────────────────────────────────────────────────

SOURCE_ROOT=/home/ubuntu/Downloads/qimsdk_samples/gst-plugins-qti-oss-1.0.r1.06800

# ─────────────────────────────────────────────────────────────────────────────
# Mode C (host build on linux workstation)
# ─────────────────────────────────────────────────────────────────────────────

LINUX_WORKSTATION_HOST=<linux-workstation-hostname>
LINUX_WORKSTATION_USER=<username>
LINUX_WORKSTATION_KEY=C:/Users/<you>/.ssh/id_ed25519_qimsdk
LINUX_WORKSTATION_PORT=22
# Why: SSH port on the linux workstation. Default is 22 (standard Linux).
#      WSL (Windows Subsystem for Linux) commonly uses port 2222.
#      To find your port, run on the linux workstation:
#        grep -E '^Port' /etc/ssh/sshd_config 2>/dev/null || echo "22"

# ─────────────────────────────────────────────────────────────────────────────
# Mode D (host build on Linux/WSL workstation — cpp-app-builder C++ SDK app)
# Reuses ALL LINUX_WORKSTATION_* keys above — no new required keys.
# ─────────────────────────────────────────────────────────────────────────────

LINUX_WORKSTATION_SDK_URL=file:///path/to/qcom-yocto-sdk-deploy.zip
# Why: Source for the Yocto standard SDK (installer .sh inside). Accepts a
#      file:// path (a share/mount visible on the workstation) or an
#      http(s):// URL. Optional if a qcom-yocto-sdk*.zip is already present
#      in LINUX_WORKSTATION_BUILD_DIR — deploy looks there first.

# ─────────────────────────────────────────────────────────────────────────────
# Mode M (post-process module — local cross-compile + device install)
# Reuses the device keys above. DEVICE_USER must be root. Both keys below are
# optional; the defaults match how qimsdk-model-onboarding artifacts are wired.
# ─────────────────────────────────────────────────────────────────────────────

DEVICE_MODELS_DIR=/root/models
# Why: Where deploy_mode_m.py pushes the model file.

DEVICE_LABELS_DIR=/root/labels
# Why: Where deploy_mode_m.py pushes labels.json / settings.json.
```

---

## When invoked — mandatory startup sequence

Every invocation follows this exact sequence. Do not skip steps.

### Step -1 — Verify Python is available

Before anything else, run:

```bash
python --version || python3 --version || py --version
```

If all three fail, Python is not installed. Tell the user:
> "Python 3 is required to run deploy. Install it from https://www.python.org/downloads/ and ensure it is on PATH. On Windows, tick 'Add Python to PATH' during installation. Then restart your terminal and try again."
**Stop here until Python is available.**

### Step 0 — Ask what the user wants to do

Before reading any files or checking any config, ask the user to pick exactly one mode from
this list — present each mode as its own separate, distinct option, never abbreviated or
grouped (e.g. never phrase it as "P or D?"):

1. **Mode — pick one:**
   - **A** — gst-launch pipeline (`pipeline.sh`), no build
   - **B** — Ubuntu on-device build (gstreamer-app-builder C app, QIMSDK source tree already on device)
   - **C** — Host build (gstreamer-app-builder C app), device is QLI 2.0, needs a Linux workstation
   - **D** — Host build (cpp-app-builder C++ SDK app), needs a Linux workstation
   - **P** — Python qimsdk app (`main.py`/`app.py`), no build
   - **M** — Post-process module (`imsdk-postproc-<module>/` artifact) — cross-compile to aarch64 on this Linux/WSL host, then install on a QLI device and verify registration
2. **Artifact path:** path to the artifact folder

Do not proceed until you have both. Mode determines which config keys are required. The subcommand is always deploy — preflight runs automatically before every deploy.

**Mode selection guide (show this if the user is unsure) — each mode below is a separate,
distinct choice, not to be merged or abbreviated when relaying to the user:**

- **Mode A** — artifact is a `pipeline.sh` (gst-launch command). No build needed.
- **Mode B** — artifact has `main.c` + `set(GST_EXAMPLE_BIN ...)`, device is Ubuntu with QIMSDK source tree on-device.
- **Mode C** — artifact has `main.c` + `set(GST_EXAMPLE_BIN ...)`, device is QLI 2.0 / host build (no build tools). Needs a Linux workstation (x86_64 or aarch64 — arch is auto-detected; WSL on either Windows x86_64 or Windows ARM works).
- **Mode D** — artifact has `main.cc` + `set(TEST_TARGET ...)` using `qti::Pipeline` / `<qti/qimsdk.h>` (cpp-app-builder). Needs a Linux workstation (x86_64 or aarch64 — arch is auto-detected; WSL on either Windows x86_64 or Windows ARM works) — **unless** a local `libqimsdk-app-builder.so*` + `qti/` headers are already available, in which case a direct local cross-compile skips the workstation entirely; see "Before the workstation flow — check for a local direct cross-compile first (Mode D-lite)" under "Mode D — C++ Standalone Host Build" before assuming the workstation is required.
- **Mode P** — artifact has `main.py` (or legacy `app.py`) using `qimsdk.Pipeline`. No build.
- **Mode M** — artifact is `imsdk-postproc-<module>/` (from `qimsdk-model-onboarding`): a `ml-postprocess-<module>.cc` + `CMakeLists.txt` for a `qtimlpostprocess` module, not a full app. Builds *on this host*, not a separate workstation — see the [Mode M](#mode-m--post-process-module-build--install) section.

Mode C and Mode D both host-build on a workstation and push a binary to the device, but they target
different builder contracts (gstreamer-app-builder's C sample apps vs cpp-app-builder's standalone
C++ SDK apps) and use different toolchains (qimsdk source tree vs the Yocto standard SDK)
— check `main.c`+`GST_EXAMPLE_BIN` (Mode C) vs `main.cc`+`TEST_TARGET` (Mode D) in the artifact.

### Step 1 — Read `configs/.env` for the selected mode

Read `configs/.env` from the repo root. Check only the keys required for the selected mode:

| Mode | Required keys |
|------|--------------|
| A | `DEVICE_IP`, `DEVICE_USER`, `DEVICE_KEY` or `DEVICE_PASSWORD` (at least one), `DEPLOY_OUTPUT_DIR` |
| B | All Mode A keys + `SOURCE_ROOT` |
| C | All Mode A keys + `LINUX_WORKSTATION_HOST`, `LINUX_WORKSTATION_USER`, `LINUX_WORKSTATION_BUILD_DIR` |
| P | All Mode A keys (no extra) |
| D | All Mode A keys + `LINUX_WORKSTATION_HOST`, `LINUX_WORKSTATION_USER`, `LINUX_WORKSTATION_BUILD_DIR` (same as Mode C) + optional `LINUX_WORKSTATION_SDK_URL` |
| M | All Mode A keys, with `DEVICE_USER=root` + optional `DEVICE_MODELS_DIR`, `DEVICE_LABELS_DIR` |

- If the file does not exist: run the config wizard for the selected mode (see below)
- If the file exists but is missing required keys for the selected mode: run the wizard for only the missing keys
- If all required keys are present: proceed to Step 1a (Mode C/D) or Step 2 (all other modes)

### Step 1a — Mode C / Mode D only: ask about SDK and repo (REQUIRED, never skip)

These SDK/repo keys must be resolved before preflight. **Prefer to fold them into the one-shot config block from the wizard** (include `LINUX_WORKSTATION_SDK_PATH`, and for Mode C `LINUX_WORKSTATION_IMSDK_PATH`, as blank lines the user can leave empty) so they cost no extra turns. Only ask them as separate questions if `configs/.env` already existed and these weren't covered — and even then, ask them together in one message, not one per turn.
**Do not skip to preflight without resolving this step.**

**Mode D — gate before asking the SDK question:** first check whether the Mode D-lite local
direct cross-compile is possible (see "Before the workstation flow — check for a local direct
cross-compile first (Mode D-lite)" under the Mode D section below) — look for a local
`libqimsdk-app-builder.so*` and `qti/` headers, or ask the user whether they have them, before
walking into the workstation/Yocto-SDK questions. Only ask the SDK question below once Mode
D-lite has been ruled out (not found, and the user has none to supply) or the user explicitly
prefers the full workstation flow.

**Mode D — SDK question (ask exactly this):**
> "Do you have the Yocto SDK installer already on the workstation — as a `.zip` or a `.sh` file?"
- **Yes** → "What is the full path to it on the workstation?" → set `LINUX_WORKSTATION_SDK_PATH`
- **No** → leave unset; deploy will download the default Yocto SDK zip from Artifactory on first run

**Mode C — SDK question (ask exactly this):**
> "Do you have the SDK installer already on the workstation — as a `.zip` or a `.sh` file?"
- **Yes** → "What is the full path to it on the workstation?" → set `LINUX_WORKSTATION_SDK_PATH`
- **No** → leave unset; SDK downloads automatically from codelinaro.org on first deploy

**Mode C — repo question (ask exactly this):**
> "Do you have `qimsdk` already cloned on the workstation?"
- **Yes** → "What is the full path to it on the workstation?" → set `LINUX_WORKSTATION_IMSDK_PATH`
- **No** → leave unset; repo clones automatically from GitHub on first deploy

### Step 2 — Run preflight for the selected mode

Always run preflight before deploying — it takes ~5s and verifies the device is reachable and ready:

```bash
python <skill-references-dir>/preflight_check.py --mode <A|B|C|P|D|M>
```

For Mode M, pass the artifact too — `--mode M --artifact-path <path>` — because its
toolchain and header checks are artifact-relative and it fails without one.

**If preflight fails with a connection or auth error, work through the recovery flow below before asking the user to do anything manually.** Never proceed to Step 3 until preflight exits 0.

---

#### Preflight Recovery Flow

**Case 1 — Host key mismatch or `FATAL ERROR: Host key not in manually configured list`**

The device was likely re-imaged. Fetch the new fingerprint — run this in PowerShell (enter password when prompted):

```powershell
ssh <DEVICE_USER>@<DEVICE_IP> "for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf \$f 2>/dev/null; done"
```

This prints one `SHA256:...` line per key type the device has. Pick the `ed25519` line if present, otherwise use `ecdsa`. Update `HOST_KEY` in `configs/.env` with that value, then continue to Case 2 to re-copy the SSH key (a re-imaged device has lost all authorized_keys).

**Case 2 — `SSH key authentication failed`**

The SSH public key is not installed on the device (new or re-imaged device). Copy it now.

**NEVER ask the user for their password through the chat interface — not even "just this once".** Always give them the plink command to run themselves. Credentials stay out of the conversation.

First confirm the HOST_KEY in `configs/.env` is current (run Case 1 if unsure). Then copy the public key to the device — run these three commands one at a time (enter password at each prompt):

```powershell
ssh <DEVICE_USER>@<DEVICE_IP> "mkdir -p ~/.ssh && chmod 700 ~/.ssh"
Get-Content "$HOME\.ssh\id_ed25519_qimsdk.pub" | ssh <DEVICE_USER>@<DEVICE_IP> "cat >> ~/.ssh/authorized_keys"
ssh <DEVICE_USER>@<DEVICE_IP> "chmod 600 ~/.ssh/authorized_keys"
```

Replace `<DEVICE_USER>` and `<DEVICE_IP>` from `configs/.env`. Do not chain these with `&&` — run each separately. You may be prompted for the password 2-3 times per command (PAM stacking — re-enter the same password each time). No output means success.

After running, re-run preflight. If it still fails with key auth, check that `DEVICE_KEY` in `configs/.env` points to the correct key file.

**Case 3 — `DEVICE_KEY` file not found**

The key file path in `configs/.env` is wrong or the file doesn't exist. Check:
```bash
ls -la <DEVICE_KEY>
```
If missing, generate a new key pair:
```powershell
ssh-keygen -t ed25519 -C "qimsdk-deploy" -f "$HOME\.ssh\id_ed25519_qimsdk"
```
Then update `DEVICE_KEY` in `configs/.env` and repeat Case 2.

**Case 4 — TCP reachable but all auth fails**

Try password auth as a fallback: uncomment `DEVICE_PASSWORD` in `configs/.env` and re-run preflight. Once preflight passes with password auth, run Case 2 to install the key, then switch back to key auth.

---

### Step 3 — State what you're about to do, then run

Tell the user: mode, artifact path, script that will run. Then run it. Do not improvise.

---

## Output review categories — sync vs async

Artifacts fall into two review categories based on how output is delivered:

| Category | Condition | Review timing |
|---|---|---|
| **Sync** | `waylandsink` present with no `filesink` (display-only), OR `qtirtspbin` as sink (RTSP-out) | **Must be reviewed live** — output cannot be recovered after the run. Pause before AND after every sync run. |
| **Async** | `filesink` present (output written to file) | File can be reviewed any time after the run. |

**For sync artifacts, when acting as orchestrator (not called from harness):**
- **Before running:** Tell the user the artifact name, what pipeline it is, what they should see on screen or stream, and ask them to confirm they are watching before you start.
- **After running:** Ask explicitly — (1) did you see the expected output? (2) did the inference results look correct? (bounding boxes on right objects, correct labels, etc.). Record their y/n answer as the G3 human score.
- **Never skip this for display or RTSP-out pipelines.** Running a display pipeline without the user watching is a wasted run with no scorable output.

## Non-interactive callers (`--no-confirm`)

When called from the eval skill or another automated context with `--no-confirm`:
- All config values come from `configs/.env`. If any required key is missing, stop and report which keys.
- Never ask interactive questions.
- If the artifact has a `waylandsink`, emit: "⚠️ Non-interactive call: pipeline writes to display — ensure Wayland compositor is running on device." Then proceed.

---

## Hard Rules

- **NEVER ask the user for a password through the chat interface** — not to install a key, not "just this once", not for any reason. If a password is needed to copy an SSH key to the device, give the user the plink command to run themselves. Credentials must not appear in the conversation.
- All SSH/SCP in deploy scripts uses **paramiko** (Python) — not plink/pscp. PuTTY is not required by the deploy scripts (it is optional for interactive manual use only).
- Always pass `HOST_KEY` fingerprint to every paramiko connection — never use AutoAddPolicy in the deploy scripts.
- Always use `timeout --signal=SIGINT --kill-after=15 30` for all gst-launch (Mode A) pipelines — both file-source and camera. 30 seconds allows for QNN/SNPE/TFLite model loading on first invocation (which can take 15-25s) plus time for PLAYING and initial inference. SIGINT (not SIGTERM) lets GStreamer flush the MP4 moov atom cleanly.
- **For Mode B/C/D C/C++ app file-source pipelines**: run to natural EOS — no timeout (5 min SSH cap). The binary exits on its own when the file ends. Using timeout before EOS produces corrupt MP4.
- **Camera pipeline retry logic (Mode A/B)**: the deploy script runs the camera pipeline first without restarting cam-server (the common case is fine). If attempt 1 fails (never reached PLAYING, or crashed, or no moov atom), it restarts cam-server, waits 3 seconds, and retries once. A second failure is a real problem — not retried again. Do not add unconditional pre-run restarts.
- **Pull output immediately after each camera run before starting the next** — camera pipelines (02, 03, c-app equivalents) share the same output filenames (`two_stream_obj_detect_out.mp4`, `three_stream_*`). The next run overwrites the previous output. Always: run → pull → run next.
- **Camera pipeline run duration: 30s for all modes** (Mode A/B/C/D). Use `timeout --signal=SIGINT --kill-after=15 30`. File-source runs to natural EOS.
- Always use `echo <PASSWORD> | sudo -S <cmd>` for any write to root-owned paths
- Never commit anything — leave git to the user
- Device config is always passed in as parameters — never hardcoded
- Never skip the upfront config stage when called standalone
- **Check port availability with `/proc/net/tcp` not `ss`** — `ss` is not available on QLI 2.0 devices. Use `cat /proc/net/tcp | grep <HEX_PORT>` where port 8900 = 22C4, port 8901 = 22C5 (4-digit hex uppercase).
- **RTSP input pipeline timing:** When you control both the RTSP source and the RTSP consumer pipeline, start source first, then start consumer exactly **3 seconds** later (not more). Longer gaps allow the source to start looping or stall before the consumer connects. Verify source port is open before starting consumer.
- **Wayland env is always set before every pipeline run** (all modes, all sink types) — `qtivoverlay` probes for a display even in file-output pipelines; setting it is harmless when no display is present. The socket must be searched across all of `/run`, not just `$(id -u)` runtime dir, because the compositor may run as a different user (e.g. `weston` uid 1000 at `/run/user/1000/wayland-1` while the pipeline runs as `root`). The deploy scripts handle this automatically; use this snippet if running manually:
  ```bash
  WS=$(find /run -maxdepth 3 -name "wayland-*" ! -name "*.lock" 2>/dev/null | head -1)
  export XDG_RUNTIME_DIR=$(dirname "$WS")
  export WAYLAND_DISPLAY=$(basename "$WS")
  ```

---

## Structured Result

The deploy script always writes `result.json` to `<DEPLOY_OUTPUT_DIR>/<artifact-name>/result.json`,
even on failure. The schema and AI result card format are defined in:

**[`references/result-format.md`](references/result-format.md)**

Read that file before rendering any deploy result. Always show the result card first.

> **Mode M uses the same `result.json`** but has no run step, so it renders the separate
> **Mode M AI Result Card** in that file. PASS requires `module_registered: true` — never
> `playing_reached`, which Mode M reports as `"N/A (no run step)"`.

---

## Output Collection

```
<DEPLOY_OUTPUT_DIR>/<artifact-name>/
├── <artifact-name>_device.log
├── <artifact-name>_build.log     (Modes B/C/D only)
└── <artifact-name>_output.<ext>
```

When called standalone, pull to `DEPLOY_OUTPUT_DIR` (from `configs/.env`) and notify user.

> **Mode M** writes to the same `<DEPLOY_OUTPUT_DIR>/<artifact-name>/` folder, but there is no
> pulled output file — the deliverable is installed on the device. Instead it leaves
> `device.log`, `build.log`, `result.json`, the gated `libml-postprocess-<module>.so`, and a
> `build/` cmake tree that is reused across runs.

---

## SSH/SCP Command Templates

### Windows host (paramiko — all deploy scripts)
The deploy scripts use paramiko internally. For interactive use from a terminal, use OpenSSH (included in Windows 10/11):
```bash
# SSH
ssh -i <KEY_FILE> <USER>@<IP> "<command>"

# SCP local → remote
scp -i <KEY_FILE> <local_file> <USER>@<IP>:<remote_path>

# SCP remote → local
scp -i <KEY_FILE> <USER>@<IP>:<remote_path> <local_path>
```

### Linux host
```bash
ssh -i <KEY_FILE> <USER>@<HOST> "<command>"
scp -i <KEY_FILE> <local_file> <USER>@<HOST>:<remote_path>
scp -i <KEY_FILE> <USER>@<HOST>:<remote_path> <local_path>
```

> **Deploy scripts always use paramiko** — see `deploy_mode_b.py`, `deploy_mode_a.py`, `deploy_mode_c.py` in `references/`. PuTTY (plink/pscp) is never needed.

---

## Mode A — gst-launch (No Build)

Use when: artifact is a `pipeline.sh` (generated by `qimsdk-gstreamer-dev`). No compilation needed. Works on any device with GStreamer and QIMSDK plugins installed.

**Script:** `references/deploy_mode_a.py`

---

### What the script does (step by step)

**A0 — Parse `pipeline.sh` and read `README.md` locally** before connecting to device:
- Read `README.md` **in full** if present — surface any prerequisites listed in "How to Run" (e.g. `wpctl set-default` for audio/AV pipelines) to the user before proceeding so they can complete them on the device
- Detect source type: `file-source` (filesrc), `camera` (qtiqmmfsrc/qticamsrc), or `rtsp` (rtspsrc)
- Extract output file path from `filesink location=<path>` (if present — display-only pipelines have none)
- Extract all input file paths from `filesrc location=<path>` (may contain `$HOME` shell variables)
- Detect if `waylandsink` is present (sets Wayland env before run regardless of sink type)
- Detect if `qtirtspbin` is present (RTSP serving **sink**, `rtsp_out=True`) — this is orthogonal to source type and does **not** make the pipeline an `rtsp` source
- **RTSP input pipelines** (`rtspsrc` — `source_type=rtsp`): cannot be run automatically — stop, print exact manual instructions, and ask the user to run and report back. Instructions to show:
  1. Push `pipeline.sh` to device: `pscp pipeline.sh ubuntu@<ip>:~/pipeline.sh`
  2. SSH in, set Wayland env, run: `bash ~/pipeline.sh`
  3. Verify: check for `Setting pipeline to PLAYING` in output; `ls -lh /home/ubuntu/Downloads/qimsdk_samples/media/output/` for any output file; pull it with `pscp`
  4. Ask user to paste the output and report what they observed
- **RTSP output pipelines** (`qtirtspbin` serving sink fed by camera/file): run automatically like any live sink — handled by the normal run path (same as `waylandsink`). Treated as a **sync** artifact (see review-timing table) — must be reviewed live.

**A1 — Verify input files exist on device** (file-source pipelines only, before pushing anything):
- For each `filesrc location=` path, expand shell variables on device (`eval echo $HOME/Downloads/qimsdk_samples/...`)
- `test -f <expanded_path>` — if any file is missing, FAIL with the exact path and stop
- **Why upfront**: avoids wasting time pushing the script only to fail 30 seconds into the run

**A2 — Push `pipeline.sh`** to `/home/<user>/pipeline.sh` via SFTP, normalizing line endings CRLF→LF. Windows editors produce `\r\n`; bash on Linux rejects `\r` as `command not found`. The deploy script always strips `\r` before pushing.

**A3 — `chmod +x`** and **`mkdir -p`** the output directory on device (if pipeline has a filesink)

**A3b — Kill stale GStreamer processes** before running:
```bash
echo <PASSWORD> | sudo -S pkill -9 -f 'gst-launch-1.0' 2>/dev/null
echo <PASSWORD> | sudo -S pkill -9 -f 'bash.*pipeline.sh' 2>/dev/null
sleep 2
# Verify — zombies (Z state) are fine, only live processes matter:
ps -eo stat,pid,cmd | grep 'gst-launch' | grep -v grep | grep -v '^Z' | wc -l
```
If count > 0 after SIGKILL: device needs reboot. Report and stop.

**Why SIGKILL directly, not SIGINT first:** Processes stuck waiting on v4l2/QNN hardware are in uninterruptible sleep — they ignore SIGINT entirely. Trying SIGINT first wastes time without helping. SIGKILL is safe here because stuck processes are in PREROLLING and have written nothing to corrupt.

**A4 — Set Wayland environment and run:**
```bash
WS=$(find /run -maxdepth 3 -name "wayland-*" ! -name "*.lock" 2>/dev/null | head -1)
export XDG_RUNTIME_DIR=$(dirname "$WS")
export WAYLAND_DISPLAY=$(basename "$WS")
timeout --signal=SIGINT --kill-after=15 30 bash /home/<user>/pipeline.sh 2>&1
```
See **Hard Rules → Wayland env** for why `/run` is searched broadly and why it is set regardless of sink type.
- **All gst-launch pipelines**: `timeout --signal=SIGINT --kill-after=15 30`. 30s allows for QNN/SNPE/TFLite model load on first invocation (can take 15-25s), PLAYING confirmation, and initial output write.
- **Camera**: same — `timeout --signal=SIGINT --kill-after=15 30`. Cam-server restart is automatic on retry if attempt 1 fails — do not restart unconditionally before every run.
- **Why SIGINT not SIGTERM**: SIGTERM kills immediately; the MP4 moov atom is never flushed. SIGINT triggers GStreamer EOS which writes the moov atom and closes the file correctly.

**A5 — Scan log** for results:
- `playing_reached = true` if any of these appear in log:
  - `Setting pipeline to PLAYING` (gst-launch format)
  - `Pipeline state changed from PAUSED to PLAYING` (C app format)
- Collect `ERROR:` lines into `error_lines`
- **Ignore (benign noise — never report as errors):**
  - `MapGbmBufInfoAddress: Mmap failed`
  - `Failed to initialize Wayland EGL display`
  - `Failed to initialize X11 EGL display`
  - `tiling.h WARNING`, `concat_opts WARNING`
  - `Internal data stream error` (normal EOS with mp4mux + `-e` flag)
  - `Got EOS from element`

**A6 — Check output file size** on device (`stat -c%s <path>`):
- Size > 0: pull to local output dir
- Size = 0: `0 bytes` — likely corrupt (pipeline didn't run long enough, or SIGTERM instead of SIGINT)
- File missing: pipeline may have written to a different path than expected
- **Fallback**: if the exact path has 0 bytes, search `find <output_dir> -name '*.mp4' -newer <sentinel>` for any MP4 written during the run
- **Display-only pipelines** (no filesink): `output_file_size = N/A` — nothing to pull

**A7 — Pull output file** via SFTP to `<DEPLOY_OUTPUT_DIR>/<artifact-name>/output.<ext>`

**A8 — Write `result.json`** to `<DEPLOY_OUTPUT_DIR>/<artifact-name>/result.json` — always written, even on failure, so failures are captured and reportable

---

## Mode P — Python qimsdk App

Use when: artifact is a Python app using `qimsdk.Pipeline` API (`main.py`, or legacy `app.py`, + `README.md`). No build step — push and run directly. Requires `qimsdk` Python package installed on device.

**Script:** `references/deploy_mode_p.py`

**Artifact structure:**
```
<artifact-name>/
├── main.py     — Python application (imports from qimsdk); app.py accepted as legacy fallback
└── README.md   — describes input files, output path
```

**What the script does:**

**P0 — Parse the app entry point + `README.md` locally** (no SSH):
- Entry point: `main.py` if present, else `app.py`; fails with a clear message if neither exists
- Source type: detect `qtiqmmfsrc`/`qticamsrc` in the app source → `camera`, else `file-source`
- Output path: only if the app source contains `filesink` — extracted from README `OUTPUT_FILE` row; `None` for display-only (waylanksink/RTSP)
- Input files: string literals matching device paths (`/home/ubuntu/Downloads/qimsdk_samples/...`, `/root/...`) in the app source + README

**P1 — SSH connect** using `configs/.env` credentials

**P2 — Push the app source** to `/tmp/deploy_p_<artifact-name>/<main.py|app.py>` on device (CRLF→LF normalized)

**P3 — Camera pre-run** (camera source only): restart cam-server (`sudo systemctl restart cam-server && sleep 3`) before every camera run — the encoder can be left wedged from a prior run.

**P4 — Ensure output dir** if app has filesink: `mkdir -p <output_dir>`

**P5 — Kill stale processes**: `pkill -9 -f '/tmp/deploy_p_<artifact-name>/<app-file>'`

**P6 — Run** (Wayland env set automatically — see Hard Rules):
```bash
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
timeout --signal=SIGKILL --kill-after=5 <N> python3 /tmp/deploy_p_.../<app-file>
```
- File-source: 45s timeout (model load ~15s + PLAYING confirmed + frames), run directly over the SSH channel.
- Camera: 30s timeout, launched **detached via `nohup`** writing to an on-device logfile
  (`/tmp/deploy_p_<artifact-name>/run.log`), which is read back in a fresh SSH command after the
  run window — a saturated camera pipeline can drop the SSH channel, and a dropped channel must
  never be misread as a run failure.

> **Stop behaviour:** `qimsdk.Pipeline.execute()` ignores SIGINT and SIGTERM in headless SSH sessions — only SIGKILL stops it reliably (GLib unix signal handler is installed but not triggered without a PTY). For file-output apps with natural EOS (file-source + filesink), the app exits on its own before timeout.

**P7 — Scan log**: PLAYING detected via `[IMSDK]...[STATE]...<name>] PLAYING`. On SIGSEGV/SIGABRT,
retry once after a 15s settle (device-state timing issue, e.g. GPU/display buffers not yet
released — not a code bug); only the retry attempt's own output is rescanned.

**P8 — moov-atom check + pull output**: for `.mp4` outputs, verify the file is a finalized, playable
MP4 via `gst-discoverer-1.0` before pulling (catches a file that has bytes but was SIGKILL'd before
the muxer trailer was written — unplayable, reported honestly, not counted as a pass). Otherwise
pull if `filesink` present; `N/A` for display-only.

**P9 — Cleanup**: `rm -rf /tmp/deploy_p_<artifact-name>/` from device

---

## Workspace Lifecycle — Mode B and Mode C (auto-provisioned)

`deploy_mode_b.py` and `deploy_mode_c.py` both call workspace setup helpers
(`workspace_setup_b.py` / `workspace_setup_c.py`) that detect the current
workspace state and run only the steps needed. **No manual workspace setup is
ever required.** The deploy script handles everything from a completely
fresh device or linux workstation.

### Mode B states (Ubuntu device — paths relative to `SOURCE_ROOT`)

| State | Indicator | Action taken |
|-------|-----------|--------------|
| 0 — nothing | `SOURCE_ROOT` dir absent | `apt-add-repository` → `apt build-dep` → `apt install` (base-dev + sample-apps + python-examples) → `apt source` |
| 1 — source downloaded | `build/Makefile` absent | cmake configure (full SDK flags) |
| 2 — cmake configured | `build/gst-sample-apps/{binary}/Makefile` absent | push source + wipe build + cmake reconfigure |
| 3 — app registered | `build/gst-sample-apps/{binary}/{binary}` absent | `make -C gst-sample-apps/{binary} -j$(nproc)` |
| 4 — binary built | binary present | push source (may have changed) + incremental make (~3s) |

`SOURCE_ROOT` is auto-discovered via glob (`/home/ubuntu/Downloads/qimsdk_samples/gst-plugins-qti-oss-*`)
if not set in `.env`. Set it to override or speed up detection.

### Mode C states (linux workstation — paths relative to `LINUX_WORKSTATION_BUILD_DIR`)

| State | Indicator | Action taken |
|-------|-----------|--------------|
| 0 — no SDK | `qcom-sdk/environment-setup-*-qcom-linux` absent | unzip `x86-qli-2.1.1-standardsdk.zip` → run SDK installer (or download ~3.5 GB first) |
| 1 — SDK installed | `qimsdk/CMakeLists.txt` absent | `git clone https://github.com/qualcomm/qimsdk.git` |
| 2 — repo cloned | `qimsdk/gstreamer/build/Makefile` absent | build + install base libraries into SDK sysroot, then cmake configure with host SDK toolchain |
| 3 — cmake configured | `gstreamer/build/gst-sample-apps/{binary}/{binary}` absent | push source + `cmake --build build --target {binary}` |
| 4 — binary built | binary present | push source + incremental cmake --build (~4s) |

**SDK zip lookup:** if `LINUX_WORKSTATION_SDK_PATH` is set, that path is used directly (a `.zip`
is unzipped to find the installer; a `.sh` is run as-is). Otherwise:
`{LINUX_WORKSTATION_BUILD_DIR}/x86-qli-2.1.1-standardsdk.zip` (x86_64 hosts)
or `arm-qli-2.1.1-standardsdk.zip` (aarch64 hosts). Downloaded from codelinaro.org if absent.
If download fails (network restricted), set `LINUX_WORKSTATION_SDK_PATH` or place the zip manually
at that path and re-run.

**Repo lookup:** if `LINUX_WORKSTATION_IMSDK_PATH` is set, that path is used directly as `imsdk_dir`
and the clone step is skipped — deploy fails with a clear message if `CMakeLists.txt` is not found
there rather than silently cloning a fresh copy. Otherwise cloned from GitHub into
`{LINUX_WORKSTATION_BUILD_DIR}/qimsdk`.

---

### Output folder layout

```
<DEPLOY_OUTPUT_DIR>/<artifact-name>/
├── device.log      ← full GStreamer stdout/stderr from run
├── result.json     ← structured result dict (always written)
└── output.<ext>    ← pulled output file (if pipeline wrote one)
```

`DEPLOY_OUTPUT_DIR` is set in `configs/.env`. Relative paths are resolved from the repo root.

---

### Structured result

See **[`references/result-format.md`](references/result-format.md)** for the full schema including `steps[]`.

---

## Mode B — Ubuntu On-Device Build

Use when: target device runs Ubuntu and has the QIMSDK source tree
(`gst-plugins-qti-oss-*`) already present on device.

Device path constants (all derived from `SOURCE_ROOT` in `configs/.env`):
```
SOURCE_ROOT:     <SOURCE_ROOT>                          ← from configs/.env
SAMPLE_APPS_DIR: <SOURCE_ROOT>/gst-sample-apps
BUILD_DIR:       <SOURCE_ROOT>/build
INSTALL_BINDIR:  /usr/bin
OUTPUT_MEDIA_DIR: /home/ubuntu/Downloads/qimsdk_samples/media/output
```

### Step 1 — Derive app metadata
Read `CMakeLists.txt`: `set(GST_EXAMPLE_BIN ...)` → binary name
Read `README.md` **in full**: output file path, source type (camera/file), run duration, and any prerequisites listed in "How to Run" (e.g. `wpctl set-default` for audio/AV pipelines). Surface any prerequisites to the user before proceeding so they can complete them on the device.

### Step 2 — Clean and recreate app dir on device
The deploy script always deletes and recreates the app dir on every run — this ensures no stale source files or ownership issues from a prior run. The script owns the workspace; the artifact is never touched.
```bash
echo <PW> | sudo -S rm -rf <SOURCE_ROOT>/gst-sample-apps/<binary-name>
echo <PW> | sudo -S mkdir -p <SOURCE_ROOT>/gst-sample-apps/<binary-name>
echo <PW> | sudo -S chown ubuntu:ubuntu <SOURCE_ROOT>/gst-sample-apps/<binary-name>
```

### Step 3 — Push source files
Push `main.c`, `CMakeLists.txt`, `README.md` via SFTP to `<SOURCE_ROOT>/gst-sample-apps/<binary-name>/`.
Normalize CRLF→LF on all text files before push. Verify each file exists on device after push.

Before this step, apply [Additional App Files](#additional-app-files--detect-and-push-from-the-readme-mode-bc) — push any qualifying sidecar file (e.g. a runtime config named in the README) to the same directory, then to its runtime device path if the app reads it from elsewhere (e.g. `/etc/configs/<name>.json`).

### Step 4 — Register app in parent CMakeLists.txt

Per the official ubuntu-build docs, new apps must be explicitly added to `gst-sample-apps/CMakeLists.txt` before running cmake:

```bash
echo 'add_subdirectory(gst-<binary-name>)' >> <SOURCE_ROOT>/gst-sample-apps/CMakeLists.txt
```

The deploy script does this automatically (idempotent — skipped if already present). After registering, wipe the build dir and re-run cmake so it configures with the new entry.

> ⚠️ The source tree also has a `foreach` loop that globs subdirs, but this only picks up new dirs reliably when cmake re-runs with an existing build dir. For new apps, explicit `add_subdirectory` is the documented and reliable approach.

### Step 5 — Re-run cmake (from BUILD_DIR)
```bash
plink ... "cd /home/ubuntu/Downloads/qimsdk_samples/gst-plugins-qti-oss-1.0.r1.06800/build && echo <PW> | sudo -S cmake \
   -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_BUILD_TYPE=None -DCMAKE_INSTALL_SYSCONFDIR=/etc \
   -DCMAKE_FIND_PACKAGE_NO_PACKAGE_REGISTRY=ON -DCMAKE_SKIP_INSTALL_ALL_DEPENDENCY=ON \
   -GUnix\ Makefiles -DCMAKE_VERBOSE_MAKEFILE=ON \
   -DCMAKE_INSTALL_LIBDIR=lib/aarch64-linux-gnu \
   -DGST_VERSION_REQUIRED=1.20.1 -DSYSROOT_INCDIR=/usr/include -DSYSROOT_LIBDIR=/usr/lib \
   -DGST_PLUGINS_QTI_OSS_INSTALL_BINDIR=/usr/bin \
   -DGST_PLUGINS_QTI_OSS_INSTALL_LIBDIR=/usr/lib/aarch64-linux-gnu \
   -DGST_PLUGINS_QTI_OSS_INSTALL_INCDIR=/usr/include \
   -DGST_PLUGINS_QTI_OSS_INSTALL_CONFIG=/etc/configs \
   -DGST_PLUGINS_QTI_OSS_LICENSE=BSD -DGST_PLUGINS_QTI_OSS_VERSION=2.0.0 \
   -DGST_PLUGINS_QTI_OSS_PACKAGE=gstreamer1.0-plugins-qcom-oss \
   -DGST_PLUGINS_QTI_OSS_SUMMARY='Qualcomm open-source GStreamer Plug-ins' \
   -DGST_PLUGINS_QTI_OSS_ORIGIN=http://www.qualcomm.com \
   -DGST_IMAGE_MAX_WIDTH=5184 -DGST_IMAGE_MAX_HEIGHT=3880 \
   -DGST_VIDEO_MAX_WIDTH=5184 -DGST_VIDEO_MAX_HEIGHT=3880 \
   -DGST_VIDEO_MAX_FPS=120/1 -DCAMERA_METADATA_VERSION=1.0 \
   -DGST_VIDEO_TYPE_SUPPORT=TRUE -DEIS_MODES_ENABLE=TRUE \
   -DVHDR_MODES_ENABLE=TRUE -DFEATURE_OFFLINE_IFE_SUPPORT=TRUE \
   .. 2>&1"
```
Save to `<artifact>_build.log`. Stop if cmake exits non-zero.

### Step 6 — Build
```bash
plink ... "cd .../build && echo <PW> | sudo -S make -C gst-sample-apps/gst-<app-dir> -j\$(nproc) 2>&1"
```

### Step 7 — Install
```bash
plink ... "cd .../build && echo <PW> | sudo -S make -C gst-sample-apps/gst-<app-dir> install 2>&1"
```

### Steps 8–11 — Run, verify, pull
See [Common Run/Pull Steps](#common-runpull-steps) below.

---

## Additional App Files — Detect and Push From the README (Mode B/C)

An artifact is not always just `main.c` + `CMakeLists.txt` + `README.md`. A leveraged/copied app may ship extra runtime files it depends on — most commonly a JSON runtime config (e.g. `config-*.json`) read via a `--config-file` flag or a hardcoded default path in `main.c`. If such a file exists in the artifact folder but is never pushed anywhere, the binary silently falls back to whatever file already happens to sit at that path on the device (stale, from prior testing, or absent) — the build and run can both report success while actually running the wrong configuration.

**Do this for every Mode B/C deploy, right after deriving app metadata (Mode B Step 1 / Mode C step C3), before pushing any files:**

1. **Read the README's file table and "Placeholders to Fill" / "How to Run" sections in full.** Any file the README names as something the app reads at runtime — a config, a JSON/txt sidecar the app opens, or any other file that looks like it was generated as part of the app itself — is a candidate, as long as it is NOT a model/media/label asset path.
2. **Check whether that filename exists in the artifact folder** (sibling to `main.c`). If it does, it must be pushed — it is part of the app, not a placeholder for the user to source themselves.
3. **Exclude model/label/media assets.** Files the README lists purely as *device-side data the user must already have or supply* — model files (`.tflite`, `.dlc`), label files (`.json`/`.txt` under a labels path), and media (`.mp4`, images) — are never pushed by the deploy skill. Those live on the device already or are the user's responsibility; only push files that are literally part of the app's own source tree.
4. **Push every qualifying file** alongside `main.c`/`CMakeLists.txt` in the same SFTP/SCP step, into the same destination directory as `main.c` (Mode B: `<SOURCE_ROOT>/gst-sample-apps/<binary-name>/`; Mode C: the linux workstation app dir, then on to the device path the app actually reads from at runtime — for a `--config-file`-style app this is the invocation path shown in the README's "How to Run", e.g. `/etc/configs/<name>.json`). Normalize CRLF→LF the same as any other pushed text file.
5. **State what you're pushing and why** before doing it — e.g. "Also pushing `config-multistream-inference.json` (referenced in README as the app's runtime config) to `/etc/configs/` on the device." This keeps the extra step visible instead of silent.

This is a generic detection rule, not a fixed file list — it must generalize to whatever app-specific sidecar files a future leveraged artifact ships, not just today's config-file case.

---

## Mode C — Host Build

Use when: target is a QLI 2.0 or other host build-based device that cannot build on-device. Requires a Linux workstation (x86_64 or aarch64 — arch is auto-detected; WSL works on either Windows x86_64 or Windows ARM).

### Prerequisites Checklist (verify all before proceeding)

**1. Linux workstation SSH port**

Find the SSH port before connecting:
```bash
grep -E '^Port' /etc/ssh/sshd_config 2>/dev/null || echo "22"
```
- Standard Linux: no output or `Port 22` → use port `22` (set `LINUX_WORKSTATION_PORT=22`)
- WSL (Windows Subsystem for Linux): typically `Port 2222` → set `LINUX_WORKSTATION_PORT=2222`

Save the result as `LINUX_WORKSTATION_PORT` in `configs/.env`.

**2. Linux workstation SSH access**

Try connecting (use the port you found above):
```bash
ssh -p <LINUX_WORKSTATION_PORT> -i ~/.ssh/id_ed25519_workstation <LINUX_WORKSTATION_USER>@<LINUX_WORKSTATION_HOST> "echo connected"
```
- If succeeds → proceed
- If fails → generate key and guide user to add it:
  ```bash
  ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_workstation -N ""
  cat ~/.ssh/id_ed25519_workstation.pub
  ```
  Ask user to run on linux workstation:
  ```bash
  echo "<pubkey>" >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
  ```
  Retry connection before proceeding.

**2. Host machine architecture**

Check if running from Windows ARM (cannot run SDK locally):
- If Windows ARM → linux workstation is required (SDK is x86_64 only)
- If Linux x86_64 → can run SDK steps locally without linux workstation

**3. Storage on linux workstation**

Check available space — SDK install needs ~5GB, imsdk repo ~500MB, build artifacts ~2GB.
**Use local disk, not NFS home** — NFS mounts often have quota limits that cause silent failures.
```bash
ssh -p <LINUX_WORKSTATION_PORT> ... "df -h /local/mnt/workspace 2>/dev/null || df -h /tmp"
```
Use `/local/mnt/workspace/<LINUX_WORKSTATION_USER>/qimsdk-build/` if available, else `/tmp/qimsdk-build/`.
Store the chosen path as `LINUX_WORKSTATION_BUILD_DIR`.

---

### One-Time Setup (skip steps already done — check before running each)

**C1 — Verify host SDK on linux workstation**

The SDK is installed under `{LINUX_WORKSTATION_BUILD_DIR}/qcom-sdk/` — the env script name is version-specific (e.g. `environment-setup-armv8-2a-qcom-linux`), so discover it by glob:
```bash
ssh ... "ls <LINUX_WORKSTATION_BUILD_DIR>/qcom-sdk/environment-setup-*-qcom-linux 2>/dev/null | head -1"
```
- If a path is returned → validate the compiler works:
  ```bash
  ssh ... "bash -c '. <env_script_path> && aarch64-qcom-linux-gcc --version 2>&1 | head -1'"
  ```
  - If output includes `aarch64-qcom-linux-gcc` version string → SDK is functional. Set `LINUX_WORKSTATION_ENV_SETUP=<env_script_path>`.
  - If compiler not found or errors → report to user: "SDK env script found but `aarch64-qcom-linux-gcc` is not working. The SDK installation may be incomplete. Please re-install the SDK at `<LINUX_WORKSTATION_BUILD_DIR>` and retry." **Stop.**
- If no path is returned → report to user: "SDK env script not found under `<LINUX_WORKSTATION_BUILD_DIR>/qcom-sdk/`. Please check that the SDK installer has been run with `-d qcom-sdk` from inside `LINUX_WORKSTATION_BUILD_DIR` and retry." **Stop.**

> **Note:** The skill does not install the host SDK automatically. SDK setup is a one-time operation requiring ~5GB of disk space; it must be done by the user before the first Mode C build.

**C2 — Verify qimsdk on linux workstation**

`qimsdk` is always expected at `{LINUX_WORKSTATION_BUILD_DIR}/qimsdk` (its `gst-sample-apps`/`gst-plugin-*` etc. live under a `gstreamer/` subdir). The deploy script checks this path and fails immediately if it is not found:
```bash
ssh ... "test -d <LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer/gst-sample-apps && echo EXISTS || echo NOT_EXISTS"
```
If `NOT_EXISTS` → clone it first:
```bash
ssh ... "mkdir -p <LINUX_WORKSTATION_BUILD_DIR> && cd <LINUX_WORKSTATION_BUILD_DIR> && git clone https://github.com/qualcomm/qimsdk.git"
```

---

### Per-App Build Steps

**C3 — Derive app metadata**
Read `CMakeLists.txt` for binary name (`GST_EXAMPLE_BIN`). Read `README.md` **in full** for output/source type and any prerequisites listed in "How to Run" (e.g. `wpctl set-default` for audio/AV pipelines). Surface any prerequisites to the user before proceeding so they can complete them on the device.

The binary name already has the `gst-qimsdk-` prefix (e.g. `gst-qimsdk-object-detection`) — enforced by the `qimsdk-gstreamer-dev` skill's CMake template. No renaming needed.

**C4 — Create app directory on linux workstation**

Use the binary name from CMakeLists.txt as the directory name directly.

> ⚠️ **Do NOT add `add_subdirectory()` to the parent CMakeLists.txt** — `qimsdk/gstreamer/gst-sample-apps/CMakeLists.txt` contains a `foreach(dir)` loop that automatically includes ALL subdirectories. Just creating the directory is sufficient. Adding an explicit entry causes a cmake conflict.

```bash
ssh ... "mkdir -p <LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer/gst-sample-apps/<BINARY_NAME>"
```

**C5 — Push source files to linux workstation**
```bash
scp ... main.c CMakeLists.txt README.md <LINUX_WORKSTATION_USER>@<LINUX_WORKSTATION_HOST>:<LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer/gst-sample-apps/<BINARY_NAME>/
```

Push CMakeLists.txt as-is — no modification needed since the binary name is already correct.

Before this step, apply [Additional App Files](#additional-app-files--detect-and-push-from-the-readme-mode-bc) — any qualifying sidecar file (e.g. a runtime config) gets pushed alongside these three.

**C6 — Source SDK env, build + install base libraries, configure, and build**

> ⚠️ **Must use `bash -c '...'` for multi-command SSH** — shell variables and `&&` chains inside double-quoted SSH strings cause "Ambiguous output redirect" errors on some shells.

> ⚠️ **Base libraries must be built and installed into the SDK sysroot before the main configure** — `gst-plugin-smartvencbin`'s `pkg_check_modules(qimsdk-smartvenc)` resolves against `$SDKTARGETSYSROOT`, which the downloaded SDK zip does not ship. Skipping this step makes the main `cmake configure` fail with `The following required packages were not found: - qimsdk-smartvenc`.

```bash
ssh ... "bash -c '. <env_script_path> && cd <LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer && cmake -B build-base -S . -DCMAKE_INSTALL_PREFIX=/usr -DENABLE_GST_PLUGIN_BASE=1 && cmake --build build-base && DESTDIR=\"\$SDKTARGETSYSROOT\" cmake --install build-base --prefix /usr'" 2>&1 | tail -10
```

> ⚠️ **Build only the specific target** — use `--target gst-qimsdk-<slug>` to avoid rebuilding all apps. `cmake --build build` alone rebuilds everything which takes much longer.

```bash
ssh ... "bash -c '. <env_script_path> && cd <LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer && cmake -B build -S . -DCMAKE_INSTALL_PREFIX=/usr -DENABLE_GST_IMSDK_PLUGINS=1 -DENABLE_GST_PLUGIN_MLTFLITE=1 -DENABLE_GST_PYTHON_EXAMPLES=1 -DENABLE_GST_SAMPLE_APPS=1 -DENABLE_GST_SAMPLE_APPS_CAMERA=1 -DENABLE_GST_PLUGIN_TOOLS=1 -DENABLE_GST_CAMERA_PLUGINS=1 -DENABLE_APP_BUILDER_CPP=1 -DENABLE_APP_BUILDER_PYTHON=1 && cmake --build build --target <BINARY_NAME> -- -j\$(nproc)'" 2>&1 | tail -10
```
Save to `<artifact>_build.log`. Stop if build fails.
Success indicator: `Built target <BINARY_NAME>`

> ⚠️ **CC/CXX may be empty after sourcing the env script via plink batch mode.** This is normal and harmless — the host compiler (`aarch64-qcom-linux-gcc`) is on PATH after sourcing even when CC is empty. cmake will find it via PATH. If cmake reports compiler not found, add explicitly: `-DCMAKE_C_COMPILER=aarch64-qcom-linux-gcc -DCMAKE_CXX_COMPILER=aarch64-qcom-linux-g++`

**C7 — Pull binary from linux workstation to local machine**

The binary is at: `<build_dir>/qimsdk/gstreamer/build/gst-sample-apps/<BINARY_NAME>/<BINARY_NAME>` — note it's in a subdirectory named after the binary itself.

> ⚠️ **pscp does not support long paths on Windows.** If the full path exceeds ~230 chars, pscp silently fails. Always pull to `C:/tmp/<BINARY_NAME>` first (short path), then push from there to the QLI device.

```bash
# Pull to short intermediate path (avoid pscp long-path failure)
mkdir -p C:/tmp/qimsdk_compiled
plink ... "cat <LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer/build/gst-sample-apps/<BINARY_NAME>/<BINARY_NAME>" > C:/tmp/qimsdk_compiled/<BINARY_NAME>
# OR use pscp if path is short enough:
pscp ... <LINUX_WORKSTATION_USER>@<LINUX_WORKSTATION_HOST>:<LINUX_WORKSTATION_BUILD_DIR>/qimsdk/gstreamer/build/gst-sample-apps/<BINARY_NAME>/<BINARY_NAME> C:/tmp/qimsdk_compiled/<BINARY_NAME>
```
Verify it's an ARM64 binary: `file <binary>` should show `ELF 64-bit LSB ... ARM aarch64`

**C8 — Push binary to QLI device**
```bash
# pscp from short path to avoid long-path issues
pscp -pw <PASSWORD> -hostkey "<HOST_KEY>" C:/tmp/qimsdk_compiled/<BINARY_NAME> <DEVICE_USER>@<DEVICE_IP>:/usr/bin/<BINARY_NAME>
plink ... "chmod +x /usr/bin/<BINARY_NAME> && echo deployed"
```

> ⚠️ **C binary $HOME paths:** If main.c contains `#define INPUT_FILE "$HOME/media/..."` these paths are string literals in C — the shell variable $HOME is NOT expanded at runtime. Manually replace `$HOME` with the actual device home directory (e.g. `/root`) in main.c before building.

**C9 — Ensure output dir on device**
```bash
plink ... "mkdir -p /home/ubuntu/Downloads/qimsdk_samples/media/output"
```

**C9b — Push any sidecar file pushed in C5 to its runtime device path**, if not already placed there directly (e.g. `/etc/configs/<name>.json` for a `--config-file`-style app) — see [Additional App Files](#additional-app-files--detect-and-push-from-the-readme-mode-bc), step 4.

### Steps C10–C12 — Run, verify, pull
See [Common Run/Pull Steps](#common-runpull-steps) below.

---

## Mode D — C++ Standalone Host Build

Use when: artifact is from **qimsdk-cpp-app-builder** — `main.cc` + `CMakeLists.txt` with
`set(TEST_TARGET "...")`, using the `qti::Pipeline` / `<qti/qimsdk.h>` C++ API and linking a single
`qimsdk-app-builder` library. This is a **different builder contract than Mode C** (which targets
gstreamer-app-builder's `main.c` + `GST_EXAMPLE_BIN` C sample apps) — do not confuse the two by
CMake shape alone; check for `TEST_TARGET` (Mode D) vs `GST_EXAMPLE_BIN` (Mode C).

Requires a Linux workstation (x86_64 or aarch64 — arch is auto-detected, same as Mode C) —
Mode D reuses every `LINUX_WORKSTATION_*` key. The key structural difference from Mode C: **Mode D
never clones or mutates a shared source tree.** Each app is cross-built **standalone, out of tree**,
against the **Yocto standard SDK** (not qimsdk) — `libqimsdk-app-builder.so` ships inside
the SDK's target sysroot, so there is no "build the C++ IMSDK SDK from source" step.

**Script:** `references/deploy_mode_d.py` (build delegated to `references/workspace_setup_d.py`)

### Before the workstation flow — check for a local direct cross-compile first (Mode D-lite)

The full Yocto-SDK-on-a-workstation flow below is the documented default, but it needs
infrastructure that may not exist yet: a Linux x86_64/WSL workstation reachable over SSH, with
passwordless sudo, and a ~5GB SDK download. Before running the Step 1a wizard or provisioning the
SDK, check whether a **lightweight local cross-compile** is possible instead — the same bare
cross-compiler technique Mode M uses for post-process modules, applied here to a full app.

This works because a cpp-app-builder binary only needs two things at link time that a plain
Linux/WSL host doesn't already have: the **app-builder runtime library**
(`libqimsdk-app-builder.so*`, aarch64) and the **`qti/` header set** (`qimsdk.h` plus its
siblings). If both are available locally, neither the Yocto SDK nor the workstation is needed.

**Check, in this order, before assuming the workstation flow is required:**

1. If `configs/.env` already has working `LINUX_WORKSTATION_*` keys and the user prefers that
   path, use the documented flow below — this check is only for when that infrastructure isn't
   set up yet.
2. Otherwise, look for a local `libqimsdk-app-builder.so*` and a `qti/` header directory
   (containing `qimsdk.h` plus siblings) — check the artifact directory, its parent, and any path
   the user has already mentioned this session.
3. **If neither is found, ask the user directly — do not silently provision the full Yocto SDK,
   and do not silently fail either:**
   > "To build this app I need either (a) a Linux x86_64/WSL workstation with the Yocto SDK — the
   > full Mode D flow, or (b) a local copy of `libqimsdk-app-builder.so` (aarch64) and the `qti/`
   > headers, which lets me cross-compile directly on this host with no workstation needed. Do you
   > have the library and headers available somewhere, or should we set up the workstation flow
   > instead?"

   Never guess a filesystem path for the library/headers and never invent a download URL for
   them — unlike the Yocto SDK, they are not published anywhere this skill knows of; they can only
   come from the user.

**If the user supplies the library + headers, build like this** (mirrors Mode M's technique):

```bash
# One-time per artifact: give the linker a resolvable unversioned name + matching SONAME
mkdir -p <artifact_dir>/build-aarch64/lib
ln -sf <path-to>/libqimsdk-app-builder.so.1.0.0 <artifact_dir>/build-aarch64/lib/libqimsdk-app-builder.so
ln -sf <path-to>/libqimsdk-app-builder.so.1.0.0 <artifact_dir>/build-aarch64/lib/libqimsdk-app-builder.so.1

aarch64-linux-gnu-g++ -std=c++17 -Wall -Wextra -O2 \
  -I <dir-containing-the-qti-headers-dir> -I <artifact_dir>/include \
  <artifact_dir>/main.cc \
  -L <artifact_dir>/build-aarch64/lib -lqimsdk-app-builder \
  -Wl,--allow-shlib-undefined \
  -Wl,-rpath,'$ORIGIN' \
  -o <artifact_dir>/build-aarch64/<target>
```

`-Wl,--allow-shlib-undefined` is required: `libqimsdk-app-builder.so`'s own transitive
dependencies (`libgstreamer-1.0.so.0`, `libgobject-2.0.so.0`, `libglib-2.0.so.0`,
`libgstqtimlbase.so.1`, `libgstqtivideobase.so.1`, yaml-cpp) exist only on the real aarch64
device, never on the build host — without this flag the linker treats their unresolved symbols
as fatal, even though they belong to an indirect shared-library dependency, not the executable
being linked. Verify the result before pushing it: `file <target>` must report
`ELF 64-bit ... ARM aarch64`.

Before running on-device, check whether `libqimsdk-app-builder.so.1` is already present at
`/usr/lib/` on the device (common on QLI images) — if so, no separate library push is needed,
the binary's `NEEDED` entry resolves via the standard loader path. If it is not present on-device,
push it alongside the binary; the `-Wl,-rpath,'$ORIGIN'` link flag above already makes the
binary look next to itself as a fallback.

### One-time setup — Yocto SDK install (auto-provisioned)

The SDK is installed once into `{LINUX_WORKSTATION_BUILD_DIR}/qcom-sdk` and reused for every app.
If not already installed, deploy resolves the SDK source in this precedence order:
1. `LINUX_WORKSTATION_SDK_PATH`, if set — an installer already on the workstation: a `.sh` (already
   extracted, run directly, no unzip) or a `.zip` (unzipped to find the `.sh` inside). Same key as Mode C.
2. Else a `qcom-yocto-sdk*.zip`, `sdk.zip`, or the arch-specific zip name (see below) already in
   `LINUX_WORKSTATION_BUILD_DIR`.
3. Else `LINUX_WORKSTATION_SDK_URL`, if set (`file://` path or `http(s)://` URL).
4. Else the workstation arch is detected (`uname -m`, same as Mode C) and the matching default
   Yocto SDK zip is downloaded:
   - x86_64: `https://artifacts.codelinaro.org/artifactory/qli-ci/flashable-binaries/meta-qcom/qcom-distro/qcom-armv8a/x86-qli-2.1.1-standardsdk.zip`
   - aarch64: `https://artifacts.codelinaro.org/artifactory/qli-ci/flashable-binaries/meta-qcom/qcom-distro/qcom-armv8a/arm-qli-2.1.1-standardsdk.zip`

Then it unzips (if needed) to find the `.sh` installer, runs it non-interactively
(`<installer>.sh -d <sdk_dir> -y`), and verifies an `environment-setup-*-qcom-linux` script exists
under `<sdk_dir>` — the script name is version-specific (e.g. `environment-setup-armv8-2a-qcom-linux`),
so it is discovered by glob, not hardcoded.

> **Note:** the Yocto SDK default is the Artifactory URL above. If the download is
> unavailable, place `qcom-yocto-sdk*.zip` in `LINUX_WORKSTATION_BUILD_DIR` and
> re-run, or set `LINUX_WORKSTATION_SDK_PATH` to a `.zip` or `.sh` installer already
> on the workstation.

### Per-app build steps

1. **Parse artifact** — extract the target name from `set(TEST_TARGET "<name>")` (fallback:
   `add_executable`/`project`), confirm `main.cc` exists.
2. **Push source to an isolated per-app dir** — `{LINUX_WORKSTATION_BUILD_DIR}/qimsdk-cpp-apps/<target>/`.
   The artifact's own `CMakeLists.txt` **is** used for the build, unmodified — it links
   `qimsdk-app-builder` via a plain `target_link_libraries()`, which cmake resolves against the
   SDK target sysroot's standard lib search path once `environment-setup-*-qcom-linux` is sourced
   (the cross `CXX` has `--sysroot` baked in). No wrapper CMakeLists.txt is generated.
3. **Configure + build** in the sourced SDK env:
   ```bash
   . <sdk_dir>/environment-setup-*-qcom-linux
   cmake -S . -B build
   cmake --build build
   ```
   Verifies the resulting binary is an aarch64 ELF (`file build/<target>` → `ELF 64-bit ... ARM aarch64`).
4. **Pull binary** from `<app_dir>/build/<target>` to `C:/tmp/qimsdk_compiled/<target>` (Windows
   long-path workaround, same as Mode C).
5. **Push to device** `/usr/bin/<target>` via `/tmp` + `mv` (`sudo mv` unless already root — same
   as Mode C), `chmod +x`.
6. **Run** — the qti C++ SDK has no built-in SIGINT handler (same as gst C apps): file-source runs
   to natural EOS with no timeout; camera uses `timeout --signal=SIGINT --kill-after=15 30` after a
   cam-server restart. YAML-config apps: replicate the README's "create target dir + copy YAML" step
   before running.
7. **Verify + pull output** — moov-atom check (`gst-discoverer-1.0`) for `.mp4` outputs, then pull;
   SIGSEGV auto-retry once after a 15s settle (Mode A's working retry pattern — not Mode C's).

> **Runtime dependency:** the built binary dynamically links `libqimsdk-app-builder.so.1`. If preflight WARNs
> it's missing on the device, install the C++ IMSDK runtime library there before deploying — the
> binary will fail to start otherwise. This is a device-provisioning step, not something deploy
> fixes automatically (Fail Fast, Don't Fix).

---

## Mode M — Post-Process Module (Build + Install)

Use when: artifact is `imsdk-postproc-<module>/` from `qimsdk-model-onboarding` — a
`ml-postprocess-<module>.cc` + `CMakeLists.txt` for a `qtimlpostprocess` post-process
**module**, not a full application. This mode is structurally different from A/B/C/D/P:

- It has **no separate Linux workstation** — the cross-compile runs directly on whatever
  Linux/WSL host is running this skill. There is no "push a binary to a workstation" step,
  and no Windows host is required (preflight skips that check for Mode M alone).
- It has **no run/pull step** — the deliverable is a shared library installed on the device
  and registered with the plugin, not a pipeline execution. Building a pipeline that uses
  `module=<name>` is `qimsdk-gstreamer-app-builder`'s job, handed off after this mode.

**Scripts:** `references/deploy_mode_m.py` (build delegated to `references/workspace_setup_m.py`)

> ### The two things this mode exists to prevent
>
> `cmake --build` exiting 0 does not mean the module is deployable, and a successful `scp`
> does not mean the device accepted it. A host-arch `.so`, a mis-named library, a mangled
> factory symbol, or a too-new glibc reference all build cleanly and fail on the device —
> and a copied module can sit at the right path, with the right name, and still be silently
> ignored by the plugin. **Never report Mode M as done on the strength of an exit code alone.**
> Done means: all four gates below passed, *and* `result.json` has `module_registered: true`.

### Host prerequisites — one-time, manual

Mode M verifies each of these and fails with the exact remedy rather than provisioning them:
one needs `sudo`, and one is a source checkout. Target host: **Ubuntu 22.04 or 24.04**, native
or WSL.

**1. Build tools**

```bash
sudo apt-get install g++-aarch64-linux-gnu cmake build-essential
```

- `g++-aarch64-linux-gnu` provides `aarch64-linux-gnu-g++` and `aarch64-linux-gnu-gcc`. **No
  Yocto SDK, no eSDK, no sysroot** — a post-process module links no IMSDK library at all.
- `cmake` must be ≥ 3.8.2 (module `CMakeLists.txt` files declare that minimum).
- `build-essential` provides `make`.

Binutils (`nm`, `objdump`, `readelf`, `file`) come with the base system and are multi-target,
so they read aarch64 objects without a cross-binutils package.

**2. The IMSDK module headers**

A post-process module compiles against exactly three headers:

```
qti-ml-post-process.h      the IModule interface -- required
qti-labels-parser.h        LabelsParser         -- if used
qti-json-parser.h          JsonValue            -- if used
```

They live in the **plugin source tree**, and are **not present in any SDK sysroot**. Get a
checkout:

```bash
git clone <gst-plugins-imsdk-url> ~/gst-plugins-imsdk
```

The headers are then at `<checkout>/gst-plugin-mlpostprocess/modules/`. Some documentation
writes this path with a `gstreamer/` prefix; a plain checkout has the plugin directories at
its root, so both layouts are probed. Point the build at a checkout in whichever way suits you:

```bash
export IMSDK_SRC=~/gst-plugins-imsdk                     # checkout root, or
export IMSDK_MODULES_INCLUDE_DIR=~/gst-plugins-imsdk/gst-plugin-mlpostprocess/modules
```

> **Preferred:** let `qimsdk-model-onboarding` vendor the three headers into the artifact's
> `include/` directory. The artifact is then self-contained and reproducible, and needs no
> checkout at build time. Record the checkout's git SHA in the artifact README so a
> stale-header-versus-plugin-ABI mismatch stays diagnosable later.

Resolution order: `--imsdk-include`, the artifact's `include/`, the artifact root,
`$IMSDK_MODULES_INCLUDE_DIR`, then a checkout (`$IMSDK_SRC`, `~/qimsdk-src`,
`~/gst-plugins-imsdk`, `~/gst-plugins-qimsdk`). First hit wins, and it never falls back to a
guess — a mismatched `qti-ml-post-process.h` is an ABI mismatch that compiles cleanly and
crashes inside `Process()`.

> **If none of the above resolves all required headers, ask the user directly — do not clone a
> checkout speculatively, and do not fall through to a stale or vendored copy from a different
> artifact.** Search the resolution order first; only if every location comes up empty (or
> incomplete — e.g. `qti-ml-post-process.h` found but `qti-labels-parser.h` missing while the
> module uses `LabelsParser`), ask something like:
> "I can't find `<missing header(s)>` in any of the usual locations (artifact `include/`,
> `$IMSDK_MODULES_INCLUDE_DIR`, or a `gst-plugins-imsdk` checkout). Do you have a
> `gst-plugins-imsdk` checkout somewhere I should point to, or a vendored copy of these headers
> I can use? If not, I can clone `<gst-plugins-imsdk-url>` for you — should I do that?"
> Never invent a header's contents or stub one out to make the build proceed — an ABI mismatch
> here compiles clean and crashes on-device inside `Process()`, which is far harder to diagnose
> than a build-time failure.

**Two traps worth knowing**

- **Sourcing an SDK shadows your tools.** If a Yocto/eSDK `environment-setup-*` script has
  been sourced in the shell, `python3` and `cmake` on `PATH` become the SDK's own copies.
  Open a clean shell for Mode M rather than one with an SDK env sourced. The build defends
  itself anyway — it neutralises `CC`/`CXX`/`CFLAGS`/`CXXFLAGS`/`OECORE_*` and friends before
  calling `cmake`, and records what it dropped in `hermetic_dropped`, because CMake seeds its
  flags from the environment on the *first* configure only: leaking `-O2 -g -pipe` produced a
  1.3 MB library where a clean environment produced 147 KB.
- **The headers are not in the sysroot.** `$SDKTARGETSYSROOT/usr/include` contains no
  `qti-ml-post-process.h`. A working cross-compiler is therefore not sufficient on its own.

`workspace_setup_m.py` and the Mode M preflight are **stdlib-only**, so they run on any
`python3` including an SDK-shadowed interpreter with no site-packages. Only the install step
needs `paramiko`, which `requirements.txt` already provides for every other mode.

`preflight_check.py` and every `deploy_mode_*.py` self-heal `paramiko`/`pyyaml` on hosts with
an externally-managed Python (PEP 668, e.g. Ubuntu 23.04+, Debian 12+): a plain system-wide
`pip install` there fails with `externally-managed-environment`, so on that specific failure
they create a dedicated venv at `~/.cache/qimsdk-deploy/.venv`, install into it, and
re-`exec` themselves under its interpreter — no manual `python3 -m venv` step needed, and no
`--break-system-packages`. The venv is shared and reused across every mode and artifact.

### Step A — Preflight (never skip)

```bash
python <skill-references-dir>/preflight_check.py --mode M --artifact-path <artifact_dir>
```

One run covers both sides: the host cross-toolchain, `cmake`/`make`/binutils, header
resolvability, artifact shape and module identity — then the device (root, `qtimlpostprocess`
present, model/label dirs writable, optional `strings`/`ldd`/`df`). Prints the exact remedy
for anything missing and exits non-zero. `--artifact-path` is required for Mode M.

### Step B — Deploy (one command: build, install, verify)

```bash
python <skill-references-dir>/deploy_mode_m.py --artifact-path <artifact_dir> \
    [--output-dir outputs/deploy] [--force] [--dry-run]
```

Build → install → verify in a single run, writing one `result.json`. Useful flags:

| Flag | What it does |
|---|---|
| `--dry-run` | Build, then stop after the read-only device checks (module dir + measured ABI). Writes nothing to the device — **use this first on an unfamiliar device.** |
| `--force` | Replace an existing module. A timestamped backup is kept either way. |
| `--static-cxx` | The ABI-gate remedy — relinks `-static-libstdc++ -static-libgcc`. |
| `--max-glibc` / `--max-glibcxx` | Override the build's ABI ceiling for a known device. |
| `--skip-abi-gate` | Last resort; recorded in `gates_skipped` and must be surfaced. |
| `--imsdk-include <dir>` | Explicit header dir; wins over all auto-detection. |
| `--so <path>` / `--skip-build` | Install an already-built `.so` instead of compiling. **Bypasses all four gates** — recorded as a warning and `build_passed: "N/A"`. |
| `--model <path>` | Explicit model file, instead of the one found in the artifact. |
| `--skip-model` / `--skip-labels` | Do not push the model / labels+settings. |

Credentials never appear on the command line — they come from `configs/.env`.

For a **device-free build** (no device on hand, just checking it compiles and gates clean),
`workspace_setup_m.py` also runs standalone and needs no `configs/.env`:

```bash
python3 <skill-references-dir>/workspace_setup_m.py <artifact_dir> [--preflight-only]
```

### Step C — Report the result honestly

Read `result.json` and render the **Mode M AI Result Card** in
`references/result-format.md`. Status is PASS only when `module_registered: true` — a clean
build and a clean copy are both real progress, but neither one is "done" on their own. Say
plainly whenever a gate was skipped or overridden, and whenever `modules_dir_source` says the
directory was *assumed*.

### The four build gates (`workspace_setup_m.py`)

Applied to the produced library, in order; any failure is a hard failure.

1. **Target architecture** — `file` must report `ARM aarch64` + `shared object`. Catches an
   ignored toolchain file (silent x86-64 build), which fails on-device with "wrong ELF class".
2. **Library filename identity** — must be exactly `libml-postprocess-<module>.so`.
   `qtimlpostprocess` resolves `module=<name>` to this filename by string concatenation, so a
   differently-named library is simply never looked for. **Never rename the output to make
   this pass** — fix `set(TARGET_NAME ...)` in the artifact instead.
3. **Unmangled `NewModule` export** — `nm -D --defined-only` must show ` NewModule` with no
   C++ mangling. Mangled means the factory is missing `extern "C"`; absent means no factory
   at all.
4. **ABI ceiling** — Ubuntu's cross-compiler links against *Ubuntu's* glibc, which can be
   newer than the device's, producing a library that builds and installs fine and then fails
   at `dlopen` with `version 'GLIBC_2.xx' not found`. Default ceiling is GLIBC_2.38 /
   GLIBCXX_3.4.32 (inferred from a module known to load on QLI 2.0) — pass measured values
   with `--max-glibc`/`--max-glibcxx` when known. Remedy for a GLIBCXX overshoot:
   `--static-cxx`.

A fifth check, `gate_needed`, is **non-fatal**: a `DT_NEEDED` entry beyond the C++ runtime
(`libstdc++`, `libm`, `libgcc_s`, `libc`, `ld-linux-aarch64`) must also exist on the device
and usually does not, so it is reported as a warning rather than a failure.

### Device-install specifics (`deploy_mode_m.py`)

- **The module directory is derived from the device, never hardcoded.** It's compiled into
  the plugin as `GST_ML_MODULES_DIR`; a sibling plugin family (`qtimlvdetection`, …) uses a
  *different* directory, so guessing wrong copies the file somewhere that never loads. The
  result records whether the path was read from the plugin binary or assumed.
- **The ABI ceiling is re-measured against the real device**, not the build's inferred
  default, and installation stops before the first write if the library needs a symbol
  version the device doesn't have. The measured values are reported as
  `suggested_build_flags` — prefer them for the next build against that device.
- **A module that already exists is never silently overwritten.** Roughly two dozen modules
  ship in the OS image; replacing one needs `--force`, and a timestamped backup
  (`<name>.so.bak-<UTC timestamp>`) is kept either way. The `.bak-` suffix matters: the plugin
  resolves modules by the exact name `libml-postprocess-<n>.so`, so a backup can never be
  picked up as a module — do not rename backups to end in `.so`. A byte-identical reinstall
  skips the backup (reported as `unchanged`) rather than accumulating copies on a rootfs that
  is routinely at 100%.
- **Installs are staged and atomic** — pushed to a temp name in the *target* directory, then
  `mv`-ed into place, so an interrupted transfer can never leave a truncated `.so` where the
  plugin will `dlopen` it. Staging through `/tmp` would not do: it is often a separate
  filesystem where `mv` degrades to copy-then-unlink.
- **Root is required; there is no `sudo` fallback.** QLI images ship without `sudo`, so
  `DEVICE_USER` must be `root` or the deploy cannot proceed at all.
- **A model whose sha256 disagrees with `model-io.json` is a hard stop**, not a warning —
  pushing a different model than the decode was written against is a silent correctness bug.
- **The GStreamer registry cache is cleared and re-inspected** if the module does not appear
  on the first `gst-inspect`, and `registry_cleared: true` records that it happened. The cache
  is a derived artifact, so clearing it is safe — but a correct install hidden behind a stale
  registry must not be reported as a failure.

### Handoff

| Need | Where |
|---|---|
| Generate the module source, or fix decode math | `qimsdk-model-onboarding` |
| Rebuild the `.so` (e.g. with `--static-cxx`) | back to Step B, `deploy_mode_m.py` |
| Build a pipeline or app that uses `module=<name>` | `qimsdk-gstreamer-app-builder` |
| Diagnose a runtime failure from GStreamer logs | `qimsdk-debug` |

---

## Common Run/Pull Steps

These steps apply to Mode B and Mode C (C app binaries). Mode A uses `deploy_mode_a.py` directly.

### Run Duration Defaults

- **Mode A** — 30s, all source types. 1 retry on camera encoder-busy.
- **Mode B** — camera: 30s with retries; file-source: natural EOS (5 min cap).
- **Mode C / D** — camera: 30s; file-source: natural EOS (5 min cap). 1 SIGSEGV retry.
- **Mode P** — SIGKILL only (no SIGINT support): camera 30s; file-source 45s.

Display/RTSP-out pipelines should be watched live on the device screen.

### Run (Mode B / Mode C)

Camera source (SIGINT for clean MP4 shutdown):
```bash
plink ... "timeout --signal=SIGINT --kill-after=15 30 <binary_name> 2>&1; exit 0"
```

File source (run to natural EOS — no timeout):
```bash
plink ... "<binary_name> 2>&1"
```

Save full output to `<artifact>_device.log`. Scan logs:
- `playing_reached=true` if `Pipeline state changed from PAUSED to PLAYING` found (C app format)
- Collect all `ERROR:` lines into `error_lines`
- **Ignore (benign):** `MapGbmBufInfoAddress: Mmap failed`, `Failed to initialize Wayland EGL display`, `Failed to initialize X11 EGL display`, `SetupXcbConnection: Failed to get xcb connection`, `tiling.h WARNING`, `concat_opts WARNING`, `Internal data stream error`, `Got EOS from element`, `Failed to set RPC polling time`, `Failed to set rpc polling`, `Failed to set powerConfig`

### Verify output file
```bash
plink ... "ls -lh <output_file_path>"
```
Missing or zero-byte → `output_file_size="missing"` or `"0 bytes"`.

### Pull output file
```bash
pscp ... <DEVICE_USER>@<DEVICE_IP>:<output_file_path> <device-output-dir>/<artifact>_output.<ext>
```

---

## Device State Failures — Recognize and Report Immediately

These are device-side issues, not pipeline bugs. Do not attempt to debug the pipeline. Report the exact symptom, save the log, and stop.

### Pipeline stuck in PREROLLING (never reaches PLAYING)

**Cause:** A previous gst-launch process is holding a hardware resource (v4l2 decoder, QNN HTP/DSP, camera encoder). New pipeline queues behind it and never gets the resource.

**How to identify:** Log shows `Pipeline is PREROLLING ...` but no `Setting pipeline to PLAYING`. Run exits after timeout with no output file.

**What the script does:** Before every run, `sudo pkill -9 -f gst-launch-1.0` + verify non-zombie count = 0. If count > 0 after SIGKILL, report and stop.

**Do NOT try SIGINT first.** Processes in uninterruptible sleep on hardware ignore SIGINT. Go straight to `sudo pkill -9`.

---

### Pipeline crashes with SIGSEGV during preroll

**Cause:** GPU/display driver buffer objects not fully released after a prior pipeline teardown — the next pipeline allocates display memory and receives null addresses. Most common after consecutive display-sink pipelines with short gaps between them.

**How to identify:** Log contains `Caught SIGSEGV` and/or `mmap: Invalid argument` / `bo cpu address failed` during preroll. The process enters a GDB spinning loop.

**What the script does:** `_scan_log` detects `Caught SIGSEGV` and returns it as `crash_reason`. The deploy script automatically waits 15 seconds and retries once before reporting failure — since the root cause is timing, a single retry with idle time covers most cases.

**Fix:** Wait for the device to fully idle between consecutive display-sink deploys. If the automatic retry also crashes, wait 30+ seconds manually before re-running. A reboot may help but is not a guaranteed fix — the driver state can persist across reboots depending on timing. The pipeline code is correct — do not modify it.

---

### Pipeline stuck — timeout reached, exit -1 from SSH channel

**Cause:** The SSH channel's wall-clock deadline was hit before the command produced an EOF. Usually means the pipeline is hung (see PREROLLING above) or the run was killed externally.

**How to identify:** Script reports `exit -1` and elapsed time equals the wall-clock limit exactly. Log is truncated with no EXIT: line.

**Fix:** Check for stale processes (PREROLLING case), reboot if crash state, then re-run.

---

## Error Handling

| Situation | Action |
|-----------|--------|
| `QMMF Recorder StartCamera Failed` in logs | Report it. Device cam-server was not running. User must restart cam-server and re-deploy. |
| `v4l2h264enc: Failed to process frame` + zero/corrupt MP4 | Report it. Hardware encoder was left busy from a prior run. User must restart cam-server and re-deploy. |
| cmake non-zero | Stop, set `build_passed=false`, save log, return result |
| make/build error | Stop, set `build_passed=false`, save log, return result |
| `ERROR:` in GStreamer logs | Collect into `error_lines`, continue unless pipeline crashes |
| Pipeline never reaches PLAYING | Set `playing_reached=false`, return result |
| Output file missing/zero | Set `output_file_size=missing`, return result |
| SSH connection failed | Stop immediately, report to caller |
| Linux workstation SSH failed (Mode C) | Report exact error and stop. User must fix SSH access. |
| SDK not found at LINUX_WORKSTATION_BUILD_DIR | Report exact path and stop. User must verify path. |

---

## Key Pitfalls

### Mode B (Ubuntu on-device) — Diagnosed and verified 2026-07-06

**1. `ENABLE_GST_SAMPLE_APPS` must be ON — default is OFF**

Symptom: cmake runs in 0.6s, `build/gst-sample-apps/` is empty, `make -C gst-sample-apps/<app>` fails with "No such file or directory".
Root cause: The root `CMakeLists.txt` has `option(ENABLE_GST_SAMPLE_APPS "..." OFF)` — sample apps are disabled by default. cmake configures the project but skips `gst-sample-apps/` entirely.
Fix: Always pass `-DENABLE_GST_SAMPLE_APPS=ON` to cmake. The deploy script does this. If you see a 0.6s cmake configure, this flag is missing.

**2. Build dir must be wiped for cmake to pick up a new app subdir**

Symptom: cmake runs but does not generate a build dir for the new app even though the source dir exists in `gst-sample-apps/`.
Root cause: cmake's `file(GLOB ...)` in the `foreach` auto-discovery loop caches results. A leftover build dir from a prior run has stale glob results that don't include the new app.
Fix: `rm -rf {build_dir} && mkdir -p {build_dir}` before every cmake run. The deploy script does this (B4 step).

**3. Build dir must be owned by ubuntu — not root**

Symptom: cmake exits 0 but writes nothing useful. Build log shows `CMake Error: Cannot open file for write: .../CMakeCache.txt.tmp... Permission denied`.
Root cause: The build dir was created by `sudo` (root-owned). cmake runs as ubuntu via NOPASSWD and cannot write its cache files.
Fix: `chown ubuntu:ubuntu {build_dir}` immediately after `mkdir -p`. The deploy script does this in the same command: `rm -rf ... && mkdir -p ... && chown ubuntu:ubuntu ...`.

**4. Binary installs to `/usr/<name>` instead of `/usr/bin/<name>`**

Symptom: build and install succeed (exit 0), but `find /usr/bin -name <binary>` returns nothing. Binary is at `/usr/<binary-name>`.
Root cause: The app's generated `cmake_install.cmake` has `DESTINATION "/usr"` hardcoded because `GST_PLUGINS_QTI_OSS_INSTALL_BINDIR` was `UNINITIALIZED` at cmake generate time. Even with `:PATH` typing in the cmake flags, the variable resolves empty in `cmake_install.cmake` for this source tree version.
Fix: The deploy script checks `/usr/<name>` as a fallback after checking `/usr/bin`. If found there, it runs the binary from that path directly (no move needed — the binary works fine from `/usr/`).

**5. Do NOT add `add_subdirectory()` to parent `gst-sample-apps/CMakeLists.txt`**

Symptom: cmake fails with "binary directory already used to build a source directory" for the new app.
Root cause: The parent `CMakeLists.txt` has a `foreach(file(GLOB ...))` loop that auto-discovers all subdirs. Adding an explicit `add_subdirectory(<app>)` line creates a duplicate entry.
Fix: Do not add `add_subdirectory`. The `foreach` glob handles it — as long as `ENABLE_GST_SAMPLE_APPS=ON` and the build dir is wiped (pitfalls 1 and 2 above).

**6. Other established pitfalls**
- Build dir is root-owned after `sudo mkdir` — always `chown ubuntu:ubuntu` immediately (see pitfall 3)
- `timeout` without `--signal=SIGINT` → SIGTERM → corrupts MP4 moov atom
- `MapGbmBufInfoAddress: Mmap failed` is benign — do not stop on it
- `gst-sample-apps-utils` is built automatically by cmake dependency tracking — do not build it manually
- `QMMF Recorder StartCamera Failed` or `v4l2h264enc Failed to process frame` — run `sudo systemctl restart cam-server` and retry. Camera server not started after reboot, or encoder left busy from prior run.


### Mode C (host build)
1. **Host SDK architecture must match the linux workstation** — `x86-qli-2.1.1-standardsdk.zip` for x86_64 hosts; `arm-qli-2.1.1-standardsdk.zip` for aarch64 hosts (e.g. WSL on ARM Windows). The skill detects host arch and picks the right zip automatically. Windows ARM with WSL2 Ubuntu (aarch64) works — the ARM SDK is available on codelinaro alongside the x86 zip.
2. **Use local disk, not NFS home** — NFS mounts often have user quotas that cause silent write failures. Use `/local/mnt/workspace/` or similar local path.
3. **Do NOT add `add_subdirectory()` to parent CMakeLists.txt** — the imsdk repo auto-discovers all subdirs via a `foreach` loop. Adding it explicitly causes "binary directory already used" cmake error.
4. **Generated apps use `gst-qimsdk-` prefix** — the `qimsdk-gstreamer-dev` skill generates binaries named `gst-qimsdk-<name>`. This avoids conflicts with the imsdk repo's own apps (`gst-ai-*`). Use the binary name from `CMakeLists.txt` (`set(GST_EXAMPLE_BIN ...)`) directly — this is BOTH the cmake target name AND the output binary filename.
5. **Binary location after build:** `<build>/gst-sample-apps/<BINARY_NAME>/<BINARY_NAME>` — the binary is in a subdirectory named after itself. Do not search in other locations.
6. **Use `bash -c '...'` for multi-command SSH** — chained commands in double-quoted SSH strings cause "Ambiguous output redirect" errors on some shells.
7. **Build only the target** — use `cmake --build build --target <name>` not `cmake --build build` which rebuilds all apps and takes much longer.
8. **Source the SDK env in every new shell** — the environment is not persistent; always `. <sdk_dir>/environment-setup-*-qcom-linux` at the start of build commands.
9. **Stale build directory** — if cmake previously failed, clean `build/` before retrying to avoid "binary directory already used" errors.
10. **CC/CXX may be empty** — `source environment-setup-*-qcom-linux` may not set CC/CXX via plink batch mode. This is normal — the host compiler is on PATH. If cmake fails to find the compiler, pass `-DCMAKE_C_COMPILER=aarch64-qcom-linux-gcc -DCMAKE_CXX_COMPILER=aarch64-qcom-linux-g++` explicitly.
11. **pscp multi-file loops** — pscp does not support wildcards or multiple source args. Loop:
    ```bash
    for f in file1 file2 file3; do pscp -pw <PW> -hostkey "<HK>" "$f" user@host:dest/; done
    ```
12. **pscp long paths** — paths > ~230 chars fail silently on Windows. Always copy artifact files to `C:/tmp/` before pscp.
13. **$HOME in C source** — `#define PATH "$HOME/media/..."` is a string literal in C; $HOME is never expanded at runtime. Manually replace `$HOME` with the actual device home directory (e.g. `/root`) in main.c before building.
14. **Re-run cmake after adding new app subdirectory** — cmake discovers subdirs at configure time, not at build time. If a new app dir is added after cmake ran, re-run cmake before building.

### Mode D (C++ standalone host build)
1. **Yocto SDK zip must match the linux workstation arch** — `x86-qli-2.1.1-standardsdk.zip` for x86_64 hosts; `arm-qli-2.1.1-standardsdk.zip` for aarch64 hosts (e.g. WSL on ARM Windows). The skill detects host arch (`uname -m`) and picks the right zip automatically, same as Mode C.

### Mode M (post-process module)
1. **The ABI ceiling is the real cost of the distro cross-compiler.** `aarch64-linux-gnu-g++` from Ubuntu's own package repo links against *Ubuntu's* aarch64 glibc, which is routinely newer than a QLI device's. The library then builds, installs, and fails only at `dlopen` with `version 'GLIBC_2.xx' not found` — which reads like a corrupt file, not a build mismatch. `workspace_setup_m.py`'s default ceiling (GLIBC_2.38 / GLIBCXX_3.4.32) is *inferred* from a module known to load; the install step *measures* the real device numbers and reports the exact `--max-glibc`/`--max-glibcxx` flags to rebuild with — prefer those measured values for the next build against that device.
2. **Never overwrite an existing module without `--force`.** Around two dozen modules (`yolov5`, `yolov8`, `mobilenet`, …) ship inside some QLI OS images. An artifact happening to share one of those names would silently replace part of `/usr/lib` on a plain `scp`. `deploy_mode_m.py` refuses unless `--force` is passed, and keeps a timestamped backup (`<name>.so.bak-<UTC timestamp>`) either way.
3. **A successful copy is not a deploy.** The only thing that proves the plugin accepted the library is `module_registered: true` in `result.json` (i.e. the module appears in `gst-inspect-1.0 qtimlpostprocess`'s `module=` enum) — never report Mode M as complete on a clean `install_module` step alone.
4. **The module directory differs by plugin family.** `qtimlpostprocess` modules live at `<libdir>/imsdk/qtimlpostprocess/modules`; `qtimlvdetection`/`qtimlvclassification`/etc. use a different directory entirely (`<libdir>/gstreamer-1.0/ml/modules`). `deploy_mode_m.py` reads the path out of the device's own plugin binary rather than assuming — trust that derivation, don't hardcode either path.
5. **No `sudo` on QLI.** `DEVICE_USER` must be `root` in `configs/.env` — there is no privilege-escalation fallback, and the script checks `id -u` before writing anything.
