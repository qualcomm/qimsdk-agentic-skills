# LE Workspace and Evidence Contract

<!-- LE_WORKSPACE_COMMON_START -->
Use this contract for every `family=downstream` request before applying an
upstream QLI reference, example, build flow, or deployment assumption.

## Required Invocation Context

Downstream work assumes the current working directory is inside a complete,
already-synced LE repo/Yocto project workspace. The QIMSDK skill repository by
itself is not such a workspace.

Before making source, property, build, or availability claims, locate the
workspace root and verify, without changing it:

- repo-manifest evidence such as `.repo/manifest.xml` or `.repo/manifests/`;
- the `poky/` tree and target QTI layers;
- the relevant component source for the task;
- any existing target build configuration, when the task depends on one.

Family resolution and workspace completeness are separate checks. A release
name, machine codename, or `family=downstream` declaration identifies the
family, but does not prove that the current directory contains the project.

If the complete project or required component is absent, stop and ask for the
correct existing workspace. Do not run `repo init`, `repo sync`, `git clone`,
`apt source`, SDK downloads, or another network provisioning flow. Do not
construct a replacement source tree beside an incomplete one. Downstream
builds, source edits, and deployment remain owned by the caller's existing LE
workspace and tooling.

## Evidence Precedence

Use the narrowest evidence available:

1. Actual target evidence supplied or collected for the request, including
   `gst-inspect-1.0`, logs, installed files, and runtime behavior.
2. Source, recipes, distro features, machine configuration, and build output in
   the current complete LE workspace.
3. The generated downstream inventory and documented per-SP exceptions.
4. Upstream QLI catalogs, examples, and patterns as a functional or topology
   baseline only.

A shared element name does not prove identical properties, pad templates,
caps, memory features, enum values, recipes, or runtime behavior. When exact
syntax matters, confirm it at precedence levels 1 or 2 before generating a
final downstream artifact.

## Upstream Reuse Boundary

The following upstream knowledge is generally reusable after local evidence
confirms the participating elements: generic GStreamer graph structure,
queue/tee/parser/mux concepts, application lifecycle, and non-QTI API patterns.

Always reassess these items for downstream:

- QTI element selection and substitutions, especially Codec2 versus V4L2;
- properties, request pads, caps, memory types, and color formats;
- sample paths, model/runtime assets, display/audio prerequisites, and service
  names;
- CMake targets, sample-app helpers, recipe integration, and install paths;
- SSH/Ubuntu deployment, SDK installation, source download, and host tooling;
- assumptions embedded in retrieved examples and verification scripts.

An upstream example is a topology seed on downstream, never proof that its
literal command or build files work unchanged.
<!-- LE_WORKSPACE_COMMON_END -->

## Capability Gates

- Command construction requires element-level local validation and the rules
  in `command-rules.md`.
- C app generation requires current-workspace evidence for sample-app headers
  or an equivalent local API contract, CMake/recipe integration, the build
  target/output, and the target install/run contract. The upstream sample-app
  layout is not automatically a valid LE build contract.
- A missing build contract blocks the C app. Offer a command artifact only
  when the user accepts that change of output type.

## Consumer Boundary

Use this skill's `plugin-catalog.md` for the LE element facts and its bundled
`qti-gst-plugin-inventory.generated.json` for source-name sanity. Inventory
entries retain the `elements[].name` interface; registration is not proof of
recipe inclusion, image installation, or runtime availability.

The caller retains its project workflow, ATT/PTT semantics, menu timing,
linting, device execution, evidence and reporting. Command construction does
not implicitly deploy or execute anything. User-supplied machine-readable
contracts take precedence over example defaults.

All bundled instructions, examples and tools are inside this skill. The
caller's complete LE project and target evidence are inputs, not sibling-skill
resource dependencies.
