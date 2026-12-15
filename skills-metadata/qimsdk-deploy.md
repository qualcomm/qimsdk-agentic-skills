---
id: qimsdk.deploy
version: 1.2
status: draft
tech_area: [qimsdk, deployment, device_execution]
skill_category: deployment
confidence_level: advisory
output_type: procedure
depends_on: []
related_skills:
  - qimsdk.gstreamer.app_builder
  - qimsdk.cpp.app_builder
  - qimsdk.python.app_builder
  - qimsdk.model_onboarding
  - qimsdk.debug
applicable_products:
  - Qualcomm Linux devices and Linux or WSL host workstations used for QIM SDK app deployment
  - Downstream LE/Yocto devices accessed by ADB with an existing project/build contract
applicable_releases:
  - "1"
region: global
required_inputs:
  - software_product_family
  - deploy_mode
  - artifact_path
  - environment_config
document_references:
  - id: skills/prod/qimsdk-deploy/SKILL.md
    revision: 1
    title: QIM SDK Deploy Skill
    section: Full skill router and deploy flow
    relationship: informational
  - id: skills/prod/qimsdk-deploy/references
    revision: 1
    title: QIM SDK Deploy Scripts and References
    section: preflight, deploy modes A/B/C/D/P/M, workspace setup
    relationship: informational
known_gaps:
  - Does not generate application artifacts.
  - Does not fix device, host, SDK, package, or credential problems during deploy.
  - Requires mode, artifact path and family-specific evidence before execution.
  - Upstream requires configs/.env for all modes; downstream does not read upstream configs or auto-provision dependencies.
  - Mode M is complete only when the result reports `module_registered: true`; a successful install step alone is insufficient.
  - Does not commit generated outputs or deployment changes.
---

# QIM SDK Deploy Metadata

## Purpose & Scope

This skill deploys, builds, runs, and retrieves outputs for existing QIM SDK artifacts on Qualcomm Linux devices and configured Linux or WSL workstations.

**In scope:**
- Mode A: deploy and run gst-launch artifacts directly on device.
- Mode B: build GStreamer C sample apps on Ubuntu device.
- Mode C: host-build GStreamer C sample apps on a Linux workstation and deploy to QLI device.
- Mode P: deploy and run Python qimsdk apps.
- Mode D: host-build C++ SDK apps against the Yocto SDK and deploy to QLI device.
- Mode M: cross-compile an `imsdk-postproc-<module>/` post-process module to aarch64 on this host, install it on a QLI device, and verify it registers in `gst-inspect-1.0 qtimlpostprocess`.
- Preflight checks, environment validation, artifact deployment, run output collection, and structured eval-style results.
- Self-contained downstream platform/workspace guidance and local A/B/C/P/D
  mode contracts; Mode A is supported, B unsupported, and C/P/D capability-gated.

**Out of scope:**
- Generating application artifacts.
- Fixing device, SDK, host, dependency, package, or credential issues during deploy.
- Running without explicit mode and artifact path.
- Committing files or modifying generated app source as part of deployment.

## When to Use This Skill

**Invoke this skill when:**
- The user asks to deploy, build, run, or evaluate an existing QIM SDK artifact on a target device.
- The user names Mode A, B, C, P, D, or M, or asks for device execution of a generated artifact.
- The task requires family-specific preflight, configuration, device validation, or output retrieval.

**Example queries:**
- "Deploy this gst-launch artifact to the device and run it."
- "Run Mode P for this Python qimsdk app."
- "Build this C++ app with Mode D and retrieve the output."
- "Cross-compile this post-process module and install it on the device."

**Do not invoke this skill when:**
- The user asks to generate an app from a prompt.
- The user asks to fix a failed generated artifact before deployment.
- The user asks to bypass preflight, credentials, or config validation.

## Required Inputs

Before applying this skill, the agent must have confirmed:

| Input | Description | Example |
|---|---|---|
| deploy_mode | Which deployment mode to use. | `A`, `B`, `C`, `P`, `D`, `M` |
| artifact_path | Path to the generated artifact folder or file. | `outputs/qimsdk-python-yolov8` |
| environment_config | Upstream mode-specific values in `configs/.env`, or downstream workspace and explicit target evidence. | device connection, workstation/build paths, or LE workspace and ADB serial |

If any required input is missing, the agent must ask before running preflight or deploy.

## Procedure / Decision Logic

### Resolve the Family First

Use this skill's own `references/sp-profiles.md`. For downstream, follow
local `workspace-contract.md`, `deploy-modes.md` and
`deploy-mode-contract.json` with the existing complete LE project and explicit
ADB device. Do not use upstream `.env`, SSH, project downloads or package
installation. C/P/D keep their mode meanings and require proven capability;
B is not remapped to another mode. The configuration and scripts below
describe the upstream branch only.

### Confirm Mode and Artifact

Ask for deploy mode and artifact path before doing anything else. Do not read `.env`, run preflight, or inspect the environment until both are known.

### Load Configuration

For upstream, read `configs/.env` fresh for the selected mode, including
Mode M. If required keys are missing, run the documented config wizard and
collect only that mode's keys. Downstream follows its local workspace/mode
contract and does not enter this configuration route.

### Run Preflight

For upstream, run `preflight_check.py` for the selected A/B/C/P/D/M mode from
the skill's own `references/` directory. Mode M requires the artifact path
and checks the local cross-toolchain without a Windows-host requirement.
Stop on any failure and report the exact error.

### Deploy

Run the mode-specific deploy script exactly as documented:
- Mode A: `deploy_mode_a.py`
- Mode B: `deploy_mode_b.py`
- Mode C: `deploy_mode_c.py`
- Mode P: `deploy_mode_p.py`
- Mode D: `deploy_mode_d.py`
- Mode M: `deploy_mode_m.py`

Do not improvise commands or try alternate paths unless explicitly documented by the skill.

### Report Results

Return the deploy/run status, command output summary, retrieved artifacts if any, and exact failure output when deployment stops.

## Source References

| Document ID | Revision | Title | Section | Relationship |
|---|---|---|---|---|
| `skills/prod/qimsdk-deploy/SKILL.md` | 1 | QIM SDK Deploy Skill | Full skill router and deploy flow | Informational |
| `skills/prod/qimsdk-deploy/references` | 1 | QIM SDK Deploy Scripts and References | preflight, deploy modes A/B/C/D/P/M, workspace setup | Informational |

**Related skill files:**
- `qimsdk.gstreamer.app_builder` - Generates gst-launch and GStreamer C artifacts that deploy handles in Modes A/B/C.
- `qimsdk.cpp.app_builder` - Generates C++ SDK artifacts that deploy handles in Mode D.
- `qimsdk.python.app_builder` - Generates Python qimsdk artifacts that deploy handles in Mode P.
- `qimsdk.model_onboarding` - Generates the `imsdk-postproc-<module>/` artifacts that deploy handles in upstream Mode M.
- `qimsdk.debug` - Diagnoses runtime failures from GStreamer logs after deployment.

## Known Exceptions / Edge Cases

| Situation | Recommended Handling |
|---|---|
| Missing or incomplete `configs/.env` | Run the documented config wizard for the selected mode, then run preflight. |
| Preflight failure | Stop immediately and report the exact failing check and error output. |
| Device, host, SDK, package, or runtime failure | Do not attempt repair during deploy; report exact output and stop. |
| Two deploys could compete for exclusive hardware resources | Run sequentially, especially for camera pipelines. |

---
