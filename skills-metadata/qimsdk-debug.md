---
id: qimsdk.debug
version: 1.2
status: draft
tech_area: [qimsdk, gstreamer, debugging, triage]
skill_category: troubleshooting
confidence_level: advisory
output_type: procedure
depends_on: []
related_skills:
  - qimsdk.deploy
applicable_products:
  - Qualcomm Linux platforms using QIM SDK GStreamer plugins (upstream QLI)
  - Downstream LE/Yocto products with GStreamer QTI plugins
applicable_releases:
  - "1"
region: global
required_inputs:
  - family
  - target_context
  - command_and_complete_output
  - gstreamer_debug_log
  - host_logcat
  - dmesg
  - disputed_element_evidence
document_references:
  - id: skills/prod/qimsdk-debug/SKILL.md
    revision: 1
    title: QIM SDK Debug Skill
    section: Family resolution and triage entry point
    relationship: informational
  - id: skills/prod/qimsdk-debug/references/sp-profiles.md
    revision: 1
    title: QIM SDK Debug SP Profiles
    section: Family and platform resolution
    relationship: informational
  - id: skills/prod/qimsdk-debug/references/workspace-contract.md
    revision: 1
    title: QIM SDK Debug Workspace and Evidence Contract
    section: Downstream workspace, evidence and capability gates
    relationship: informational
  - id: skills/prod/qimsdk-debug/references/debug-routing.md
    revision: 1
    title: QIM SDK Debug Routing
    section: LE evidence collection, symptom routing and reporting rules
    relationship: informational
  - id: skills/prod/qimsdk-debug/references/plugin-catalog.md
    revision: 1
    title: QIM SDK Debug Plugin Catalog
    section: Downstream LE plugin facts and limitations
    relationship: informational
  - id: skills/prod/qimsdk-debug/references/command-rules.md
    revision: 1
    title: QIM SDK Debug Command Rules
    section: LE element validation and command evidence
    relationship: informational
  - id: skills/prod/qimsdk-debug/references
    revision: 1
    title: QIM SDK Debug References
    section: Bundled GStreamer triage and per-element analysis references
    relationship: informational
known_gaps:
  - Does not modify source code, services, or the target device as part of diagnosis.
  - Downstream source-level conclusions require the relevant component and recipe in a complete current LE project; without that evidence, implementation conclusions remain unverified.
  - Log-only triage can identify evidence and likely routing, but cannot establish unverified implementation details or a root cause unsupported by the logs.
  - Does not guarantee that an element or property exists on a particular target; disputed availability requires current workspace or target evidence.
---

# QIM SDK Debug Metadata

## Purpose & Scope

This skill triages and analyzes QIM SDK GStreamer application and plugin issues using command output, GStreamer logs, device logs, and bundled platform/plugin references. It first resolves the target software-product family, then applies the matching upstream or downstream diagnostic guidance.

**In scope:**
- Resolving upstream QLI versus downstream LE/Yocto from a caller declaration or workspace evidence.
- Routing GStreamer failures to relevant plugin, subsystem, and evidence sources.
- Analyzing supplied GStreamer debug output and correlating it with host `adb logcat`, `dmesg`, command output, and target inspection.
- Using bundled per-element references for upstream triage and LE-specific catalogs, routing, and evidence rules for downstream triage.

**Out of scope:**
- Editing source, changing services, or modifying the device as part of diagnosis.
- Treating upstream examples or catalogs as proof of downstream implementation or target availability.
- Presenting log-only implementation conclusions as verified.

## When to Use This Skill

**Invoke this skill when:**
- The user asks to debug, analyze, or triage a QIM SDK GStreamer application or plugin issue.
- The request includes GStreamer errors, a failing pipeline/command, plugin behavior, or device logs.

**Do not invoke this skill when:**
- The user asks to generate or modify an application rather than diagnose it; use the corresponding builder skill.
- The requested action is deployment or device execution rather than troubleshooting; use `qimsdk.deploy`.

## Required Inputs

Before asserting a root cause, establish or request the following evidence:

| Input | Description | Example |
|---|---|---|
| family | Caller-declared `family=upstream`/`family=downstream`, or evidence sufficient to resolve it from the workspace. | `family=downstream`, or a QLI/Yocto workspace indicator |
| target_context | Target SP and release, `Meta_Build_ID`, selected camera id when relevant, and run type. | SP/release/build, camera id, ATT/E2E, manual MMF validation, or AI pipeline |
| command_and_complete_output | Exact command or script and the complete terminal output. | Full pipeline launch and resulting errors |
| gstreamer_debug_log | GStreamer log captured with categories relevant to the failing path. | `GST_DEBUG` output including the affected element and caps |
| host_logcat | Host-side `adb logcat -b all` captured concurrently when available for the target. | Complete logcat capture for the failing run |
| dmesg | Kernel/device log evidence relevant to the reported failure. | Camera, V4L2, DMA/ION/GBM, Codec2/VIDC messages |
| disputed_element_evidence | `gst-inspect-1.0` or current workspace evidence for any disputed element/property. | `gst-inspect-1.0 <element>` output |

Missing evidence should be requested rather than replaced with an assumed cause. Where the skill's baseline evidence applies, collect the full set before making a root-cause assertion.

## Procedure / Decision Logic

### Resolve the Family First

Use a caller-declared family when supplied. Otherwise resolve it from workspace evidence using the bundled SP profiles. If the family remains ambiguous, ask; do not guess. For downstream triage, read the local workspace contract, debug routing, and plugin catalog before applying element-level references. For upstream triage, use the bundled CoT references without applying LE-only catalog entries.

### Collect and Route Evidence

Use the exact command and complete output with relevant GStreamer logs. Correlate device evidence such as logcat and `dmesg`; request `gst-inspect-1.0` output for disputed elements or properties. Route by the actual element names and symptoms. On downstream, use current complete LE workspace evidence for source-level claims and never clone upstream during triage.

### Report the Diagnosis

Identify the earliest failing log line and distinguish it from cascading errors. Request missing logs rather than inventing a root cause. If source evidence is unavailable, state that implementation conclusions are unverified and limit the result to log/device evidence.

## Source References

| Document ID | Revision | Title | Section | Relationship |
|---|---|---|---|---|
| `skills/prod/qimsdk-debug/SKILL.md` | 1 | QIM SDK Debug Skill | Family resolution and triage entry point | Informational |
| `skills/prod/qimsdk-debug/references/sp-profiles.md` | 1 | QIM SDK Debug SP Profiles | Family and platform resolution | Informational |
| `skills/prod/qimsdk-debug/references/workspace-contract.md` | 1 | QIM SDK Debug Workspace and Evidence Contract | Downstream workspace, evidence and capability gates | Informational |
| `skills/prod/qimsdk-debug/references/debug-routing.md` | 1 | QIM SDK Debug Routing | LE evidence collection, symptom routing and reporting rules | Informational |
| `skills/prod/qimsdk-debug/references/plugin-catalog.md` | 1 | QIM SDK Debug Plugin Catalog | Downstream LE plugin facts and limitations | Informational |
| `skills/prod/qimsdk-debug/references/command-rules.md` | 1 | QIM SDK Debug Command Rules | LE element validation and command evidence | Informational |
| `skills/prod/qimsdk-debug/references` | 1 | QIM SDK Debug References | Bundled GStreamer triage and per-element analysis references | Informational |

**Related skill files:**
- `qimsdk.deploy` — Runs or deploys existing artifacts; use when deployment rather than diagnosis is requested.

## Known Exceptions / Edge Cases

| Situation | Recommended Handling |
|---|---|
| The software-product family cannot be resolved from the caller or workspace | Ask for clarification; never guess the family. |
| Downstream source-level diagnosis is requested but the complete current LE project/component is unavailable | Continue only with log/device evidence if useful, label implementation conclusions unverified, and do not clone or download upstream source. |
| An element or property is disputed | Request target `gst-inspect-1.0` output or verify against the current complete LE workspace; bundled registration evidence alone does not prove runtime availability. |
| Logs show multiple failures | Report the earliest failing line and separate it from cascading errors; request missing evidence rather than asserting an unsupported cause. |

---
