#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 UnionTech Software Technology Co., Ltd.
#
# SPDX-License-Identifier: LGPL-3.0-or-later
"""Resolve the i386 package closure used by the org.deepin.base.compat.i386 extension.

Reads the Debian package indexes of the base 25.2.2 snapshot, expands the seed
list in packages.seed recursively through Depends/Pre-Depends (i386 only), and
writes packages.lock with one line per package:

    <name> <version> <filename> <sha256>

The lock file is consumed by gen-linglong.py, which renders linglong.yaml.
"""

import argparse
import glob
import gzip
import os
import re
import sys

# Packages that exist in the snapshot but must never be shipped inside an
# extension layer: packaging glue, maintainer tooling, or packages that would
# duplicate what the base already provides in the same paths.
SKIP = {
    "debconf",
    "dpkg",
    "install-info",
    "python3",
    "python3-minimal",
    "python3.12",
    "python3.12-minimal",
    "libpython3.12-stdlib",
    "libpython3.12-minimal",
    "libpython3.12",
    "media-types",
    "mime-support",
    "ucf",
    "base-files",
    "base-passwd",
    "sensible-utils",
}

# Dependencies qualified with :any/:native point at host tooling (for example
# mesa-vulkan-drivers depends on python3:any only for a helper script). Those
# are install-time concerns and are irrelevant for a plain file payload.
FOREIGN_QUALIFIER = re.compile(r":(?:any|native)$")

# Virtual packages we cannot resolve to a file payload.
VIRTUAL_OK = set()


def stanzas(path):
    current = {}
    with gzip.open(path, "rt", errors="replace") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if not line.strip():
                if current:
                    yield current
                    current = {}
                continue
            if line[0] in " \t":
                continue
            key, _, value = line.partition(": ")
            current[key] = value
    if current:
        yield current


def load_index(repo_dir):
    """Return {name: {arch: stanza}} for every package in the snapshot."""
    index = {}
    sources = sorted(glob.glob(os.path.join(repo_dir, "*.Packages.gz")))
    if not sources:
        sys.exit(f"no Packages.gz found in {repo_dir}")
    for path in sources:
        for stanza in stanzas(path):
            name = stanza.get("Package")
            if not name:
                continue
            index.setdefault(name, {})[stanza.get("Architecture", "")] = stanza
    return index


def split_depends(value):
    for group in value.split(","):
        group = group.strip()
        if not group:
            continue
        alternatives = []
        for alternative in group.split("|"):
            alternative = alternative.strip()
            if not alternative:
                continue
            name = alternative.split("(", 1)[0].strip()
            alternatives.append(name)
        if alternatives:
            yield alternatives


# pick() results: TAKE ships the package, SKIP is a deliberate omission,
# MISSING means the snapshot has no i386 stanza for the name.
TAKE, SKIP, MISSING = "take", "skip", "missing"


def pick(index, name):
    """Classify one dependency name."""
    if FOREIGN_QUALIFIER.search(name) or name in SKIP:
        return SKIP, None
    stanza = index.get(name, {}).get("i386")
    if stanza is None:
        return MISSING, None
    return TAKE, stanza


def resolve(index, seeds):
    resolved = {}
    queue = list(seeds)
    missing = set()
    while queue:
        name = queue.pop(0)
        if name in resolved:
            continue
        verdict, stanza = pick(index, name)
        if verdict == SKIP:
            continue
        if verdict == MISSING:
            missing.add(name)
            continue
        resolved[name] = stanza
        for field in ("Pre-Depends", "Depends"):
            for alternatives in split_depends(stanza.get(field, "")):
                # Debian semantics: the first alternative that the snapshot
                # can satisfy wins; the rest are not pulled in.
                chosen = None
                for alternative in alternatives:
                    alternative_verdict, _ = pick(index, alternative)
                    if alternative_verdict == TAKE:
                        chosen = alternative
                        break
                if chosen is None:
                    continue
                queue.append(chosen)
    return resolved, missing


def load_dist(repo_dir):
    """Derive the distribution identity of the snapshot from its Release files."""
    fields = {}
    suites = set()
    components = set()
    for path in sorted(glob.glob(os.path.join(repo_dir, "*.Release"))):
        with open(path, "rt", errors="replace") as handle:
            for line in handle:
                key, _, value = line.strip().partition(": ")
                if key and value and key not in ("Description", "Architecture"):
                    fields.setdefault(key, value)
        # <suite>_<version>_<component>_binary-<arch>.Release
        stem = os.path.basename(path).split("_binary-")[0]
        parts = stem.split("_")
        suites.add(parts[0])
        if len(parts) > 2:
            components.add(parts[2])

    if not suites:
        return None
    return {
        "suite": "/".join(sorted(suites)),
        "component": " ".join(sorted(components)),
        "origin": fields.get("Origin", ""),
        "label": fields.get("Label", ""),
        "release": fields.get("Version", ""),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="directory holding *.Packages.gz")
    parser.add_argument("--seed", default="packages.seed", help="seed package list")
    parser.add_argument("--output", default="packages.lock", help="lock file to write")
    args = parser.parse_args()

    with open(args.seed, "rt") as handle:
        seeds = [
            line.split("#", 1)[0].strip()
            for line in handle
            if line.split("#", 1)[0].strip()
        ]

    index = load_index(args.repo)
    resolved, missing = resolve(index, seeds)

    unsatisfied = sorted(name for name in set(missing) if name not in resolved)
    if unsatisfied:
        sys.exit("unresolved i386 dependencies: " + " ".join(unsatisfied))

    dist = load_dist(args.repo)
    if dist is None:
        sys.exit(f"no *.Release found in {args.repo}, cannot record package provenance")
    with open(args.output, "wt") as handle:
        handle.write("# SPDX-FileCopyrightText: 2026 UnionTech Software Technology Co., Ltd.\n")
        handle.write("# SPDX-License-Identifier: LGPL-3.0-or-later\n")
        handle.write("# dist: {} {} (release {})\n".format(
            dist["origin"], dist["suite"], dist["release"]))
        handle.write("# component: {}\n".format(dist["component"]))
        handle.write("# <name> <version> <filename> <sha256>\n")
        for name in sorted(resolved):
            stanza = resolved[name]
            handle.write(
                "{} {} {} {}\n".format(
                    name,
                    stanza["Version"],
                    stanza["Filename"],
                    stanza["SHA256"],
                )
            )

    total = sum(int(resolved[name].get("Size", 0)) for name in resolved)
    print(f"resolved {len(resolved)} i386 packages, {total / (1024 * 1024):.1f} MiB download")


if __name__ == "__main__":
    main()
