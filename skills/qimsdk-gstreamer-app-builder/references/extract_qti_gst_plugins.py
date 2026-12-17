#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
"""Extract QTI GStreamer element inventory from gst-plugins-qti-oss source.

This is a lightweight static extractor. It records direct gst_element_register()
element names, source files, simple GObject property names, and repository
branch/commit metadata. It does not prove recipe, image, or runtime availability.
Complex build-time macro registrations are recorded as unresolved instead of
guessed.
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path


SOURCE_SUFFIXES = {".c", ".cc", ".cpp"}
REGISTER_RE = re.compile(
    r"gst_element_register\s*\([^,]+,\s*(?:\"([^\"]+)\"|G_STRINGIFY\s*\(\s*([A-Za-z0-9_]+)\s*\))",
    re.S,
)
PROP_RE = re.compile(r"g_param_spec_[a-z_]+\s*\(\s*\"([^\"]+)\"", re.S)
PLUGIN_DEFINE_RE = re.compile(r"GST_PLUGIN_DEFINE\s*\((.*?)\)\s*;?", re.S)


def git_value(repo, *args):
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), *args],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return ""


def classify_element(name, relpath):
    path = relpath.lower()
    if "codec2" in path or name.startswith("qtic2"):
        return "codec"
    if "qmmfsrc" in path or "cam" in name:
        return "camera"
    if "packer" in path or name in {"qtijpegenc", "qtidngpacker", "qtijpegpacker"}:
        return "image-snapshot"
    if (
        "ml" in path
        or name.startswith("qtiml")
        or name in {"qtibatch", "qtiobjtracker", "qtihexagon"}
    ):
        return "ml-ai"
    if any(token in path for token in ("overlay", "composer", "vsplit", "vtransform")):
        return "video-graphics"
    if any(token in path for token in ("socket", "rtsp", "redis", "msgbroker")):
        return "transport"
    return "utility"


def looks_like_plugin_repo(path):
    return path.is_dir() and any(path.glob("gst-plugin-*"))


def looks_like_le_workspace(path):
    manifest = (path / ".repo/manifest.xml").is_file() or (path / ".repo/manifests").is_dir()
    return manifest and (path / "poky").is_dir()


def discover_repo(workspace):
    """Locate the component in an existing LE workspace without provisioning."""
    workspace = workspace.resolve()
    roots = []
    for candidate in (workspace, *workspace.parents):
        if looks_like_le_workspace(candidate):
            roots.append(candidate)
            break
    if workspace.is_dir():
        roots.extend(
            child
            for child in workspace.iterdir()
            if child.is_dir() and looks_like_le_workspace(child)
        )
    candidates = []
    for root in roots:
        candidates.extend(
            (
                root / "src/vendor/qcom/opensource/gst-plugins-qti-oss",
                root / "vendor/qcom/opensource/gst-plugins-qti-oss",
                root / "gst-plugins-qti-oss",
            )
        )
    matches = []
    for candidate in candidates:
        candidate = candidate.resolve()
        if looks_like_plugin_repo(candidate) and candidate not in matches:
            matches.append(candidate)
    if len(matches) > 1:
        joined = "\n".join(f"  {path}" for path in matches)
        raise SystemExit(
            "multiple gst-plugins-qti-oss trees found; pass --repo explicitly:\n"
            + joined
        )
    return matches[0] if matches else None


def extract_repo(repo):
    elements = {}
    unresolved = []
    for path in sorted(repo.rglob("*")):
        if path.suffix not in SOURCE_SUFFIXES:
            continue
        relpath = path.relative_to(repo).as_posix()
        text = path.read_text(encoding="utf-8", errors="ignore")
        props = sorted(set(PROP_RE.findall(text)))
        for match in REGISTER_RE.finditer(text):
            literal, macro = match.groups()
            if literal:
                item = elements.setdefault(
                    literal,
                    {
                        "name": literal,
                        "source": relpath,
                        "category": classify_element(literal, relpath),
                        "properties": [],
                    },
                )
                item["properties"] = sorted(set(item["properties"]) | set(props))
            else:
                unresolved.append({"macro": macro, "source": relpath, "properties": props})
    return {
        "schema_version": 2,
        "inventory_scope": "source-registration",
        "runtime_authoritative": False,
        "repo": str(repo),
        "branch": git_value(repo, "rev-parse", "--abbrev-ref", "HEAD"),
        "commit": git_value(repo, "rev-parse", "--short", "HEAD"),
        "elements": sorted(elements.values(), key=lambda item: item["name"]),
        "unresolved_registrations": unresolved,
    }


def write_markdown(data, out):
    lines = [
        "# QTI GStreamer Plugin Inventory",
        "",
        "Generated from local `gst-plugins-qti-oss` source.",
        "",
        "> This is a source-registration inventory. It does not prove that a",
        "> recipe built the element or that the target image installed it.",
        "",
        f"- Repo: `{data.get('repo', '')}`",
        f"- Branch: `{data.get('branch', '')}`",
        f"- Commit: `{data.get('commit', '')}`",
        f"- Elements: {len(data.get('elements', []))}",
        "",
        "## Elements",
        "",
        "| Element | Category | Source | Notable properties |",
        "|---|---|---|---|",
    ]
    for item in data.get("elements", []):
        props = ", ".join(f"`{prop}`" for prop in item.get("properties", [])[:16])
        if len(item.get("properties", [])) > 16:
            props += ", ..."
        lines.append(
            f"| `{item['name']}` | {item['category']} | `{item['source']}` | {props or '-'} |"
        )
    if data.get("unresolved_registrations"):
        lines.extend(["", "## Unresolved Macro Registrations", ""])
        for item in data["unresolved_registrations"]:
            lines.append(f"- `{item['macro']}` in `{item['source']}`")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    default_repo = os.environ.get("QTI_GST_PLUGINS_REPO", "")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        default=default_repo,
        help="Path to gst-plugins-qti-oss checkout.",
    )
    parser.add_argument(
        "--workspace",
        default=str(Path.cwd()),
        help="Existing complete LE workspace used for component discovery.",
    )
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-md", required=True)
    args = parser.parse_args()

    repo = Path(args.repo).resolve() if args.repo else discover_repo(Path(args.workspace))
    if repo is None:
        raise SystemExit(
            "gst-plugins-qti-oss was not found in the current complete LE "
            "workspace; pass --repo or QTI_GST_PLUGINS_REPO. No project was "
            "downloaded or cloned."
        )
    if not repo.exists():
        raise SystemExit(f"repo does not exist: {repo}")
    data = extract_repo(repo)
    Path(args.out_json).write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    write_markdown(data, Path(args.out_md))
    print(f"wrote {args.out_json}")
    print(f"wrote {args.out_md}")


if __name__ == "__main__":
    main()
