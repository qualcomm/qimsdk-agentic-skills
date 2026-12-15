# SP Profiles — Family Resolution

This skill-local file resolves whether a request targets a
**downstream (LE / Yocto)** software product or an **upstream (QLI / Ubuntu)**
platform. It is self-contained and does not depend on a caller's orchestration
skill.

## Downstream (LE) Software Products

| SP | Release | GPU | Local workspace | Machine codename |
|---|---|---|---|---|
| Kailua LE | `QCS8550.LE.1.0` | GPU | `$LOCAL_WORKSPACE/kailua` | — |
| Lanai LE | `QCS8625.LE.1.0` | NonGPU | `$LOCAL_WORKSPACE/lanai` | — |
| Eliza LE | `CQ7790M.LE.1.0` (bringup notes mention `CQ7790M.LE.1.5`) | GPU | `$LOCAL_WORKSPACE/eliza` | — |
| Pakala LE | `CQ8750S.LE.1.0` | GPU | `$LOCAL_WORKSPACE/pakala` | `sun` |
| Molokai LE | `CQ8845.LE.1.0` | GPU | `$LOCAL_WORKSPACE/molokai` | `alor` |
| Maili LE | `CQ8950.LE.1.0` | developing | `$LOCAL_WORKSPACE/maili` | — |

Do not include LU 8550 by default.

Machine codenames differ from product names. Molokai builds report
`MACHINE = "alor"`, Pakala reports `MACHINE = "sun"`. Never assume the product
name appears anywhere in the build configuration.

Future LE SPs default to the downstream family.

## Upstream (QLI) Platforms

| Platform | Evidence in upstream corpus |
|---|---|
| QCS6490 | documented |
| Qualcomm Dragonwing IQ-9075 | documented |
| QCS5430 | no upstream evidence — require `gst-inspect-1.0` proof |
| Qualcomm Dragonwing IQ-8275 | no upstream evidence — require `gst-inspect-1.0` proof |
| Qualcomm Dragonwing IQ-615 | no upstream evidence — require `gst-inspect-1.0` proof |

The three unverified entries are grouped into the upstream family by platform
lineage, not by observed evidence. Treat their element availability as unproven
until a device `gst-inspect-1.0` confirms it.

## Resolution Procedure

1. **Caller declared a family** — use it. Downstream-only orchestrators declare
   `family=downstream`; do not re-derive their declaration.
2. **No declaration** — resolve from workspace evidence:

| Evidence | Resolution |
|---|---|
| `.repo/manifest.xml` or `.repo/manifests` carries an `AU_LINUX_EMBEDDED_LE.*` tag | downstream |
| `build-*/conf/auto.conf` defines `MACHINE` (e.g. `alor`, `sun`) | downstream — map the codename to the SP |
| `poky/` layer tree plus a bitbake environment | downstream |
| Ubuntu or QLI device, SSH deployment context, `qcom-armv8a` SDK | upstream |

3. **Cannot resolve** — ask. Never guess a family, and never fall back to a
   default. A wrong family silently produces a command that fails on the target.

After resolving `downstream`, separately apply `workspace-contract.md`. By
default, the current working directory must be inside the complete existing LE
project. Resolution evidence alone does not authorize downloading, cloning, or
creating missing project content.

### Worked Example

Workspace `/local/mnt/workspace/<user>/molokai/au348` carries
`AU_LINUX_EMBEDDED_LE.PRODUCT.12.0_TARGET_ALL.01.312.348` and
`build-qti-distro-fullstack-debug/conf/auto.conf` with `MACHINE ?= "alor"`.
Resolution: **downstream, Molokai LE**.

## Per-SP Exceptions

Element availability is not uniform across LE SPs. Known deviations from the
generated inventory:

| SP / build | Exception |
|---|---|
| Pakala `cau066` (machine `sun`) | Does not register `qticamsrc`, `qtisync`, `qtiuridecodebin`. `qtic2venc` lacks `cac`, `chroma-qp-offset`, `encoding-mode`, `time-delta-based-rc`. |
| Molokai `au348` (machine `alor`) | Registers all 54 elements in the generated inventory. Codec2 build config is `CODEC2_CONFIG_VERSION_MAJOR=2`, `MINOR=2` — the only machine using minor 2; kalama, pineapple, kera, sun, and pebble use 2.1. |

When an exception matters to the command being built, say so and request
`gst-inspect-1.0 <element>` output from the target rather than assuming.

## Inventory Selection Precedence

Narrowest evidence wins:

1. Caller-provided `gst-inspect-1.0` output from the actual target.
2. Current-workspace source/recipe evidence and this skill's bundled
   source-registration inventory, when present.
3. Placeholder plus an explicit request for device evidence.

## Known Limitation

The generated inventory records property names per **source file**, not per
element. Two elements registered in one source file share a merged property
list. Matching element names therefore do not guarantee matching properties.
Property-level claims need `gst-inspect-1.0` confirmation.
