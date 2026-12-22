# org.deepin.base.compat.i386

32-bit (i386) runtime libraries for `org.deepin.base`, shipped as a linyaps
extension (`kind: extension`) the same way
[`org.deepin.driver.display.nvidia`](../linglongdev_org.deepin.driver.display.nvidia)
ships proprietary display drivers.

## Why

`org.deepin.base` is a pure x86_64 root filesystem: there is no 32-bit loader,
no `libc6:i386`, no 32-bit Mesa. Applications whose payload includes 32-bit
code — Steam and the Windows games it launches under Proton are the motivating
case — cannot execute those binaries at all.

This extension provides that missing half of the system as an optional layer:

| Component | Package(s) |
| --- | --- |
| Loader and C/C++ runtime | `libc6`, `libgcc-s1`, `libstdc++6` |
| Compression / core | `zlib1g`, `liblzma5`, `libzstd1`, `libbz2-1.0`, `libexpat1`, `libglib2.0-0` |
| X11 client stack | `libx11-6`, `libxext6`, `libxrandr2`, `libxi6`, `libxcursor1`, `libxkbcommon0`, … |
| 32-bit GL/EGL/GLES/Vulkan | `libglvnd0`, `libglx-mesa0`, `libegl-mesa0`, `libgl1-mesa-dri`, `mesa-vulkan-drivers`, `libvulkan1`, … |
| Audio | `libasound2`, `libpulse0`, `libopenal1` |
| UI / integration | `libgtk-3-0`, `libgtk2.0-0`, `libpango-1.0-0`, `libnss3`, `libcups2`, `libdbus-1-3` |

The exact closure is `packages.lock` (152 packages, ~104 MiB of `.deb`
downloads, ~413 MiB installed).

## How it works

The layer is mounted read-only at `/opt/extensions/org.deepin.base.compat.i386`
and the base declares it in its `package.extensions`. Two mechanisms make the
32-bit content usable:

1. **Library lookup.** linyaps appends `include
   /opt/extensions/<id>/etc/ld.so.conf` to the container's
   `ld.so.conf.d/zz_deepin-linglong-app.conf`. This extension ships that file
   pointing at its own `usr/lib/i386-linux-gnu`, so the container's `ldconfig`
   indexes the 32-bit libraries next to the 64-bit ones.

2. **Interpreter lookup.** 32-bit ELF executables hardcode
   `PT_INTERP=/lib/ld-linux.so.2`. The kernel resolves that before any
   userspace environment exists, so `ld.so.conf` and `LD_LIBRARY_PATH` cannot
   help. `org.deepin.base` therefore ships `/lib/ld-linux.so.2` and
   `/usr/lib/i386-linux-gnu` as symlinks into the extension mount point; see
   `mkosi.postinst` in the base project. Both links dangle harmlessly when the
   extension is not installed, and `ldconfig` skips dangling directory entries.

Vulkan manifests are rewritten at build time to point inside the extension, so
the 32-bit ICDs never require a global `VK_ICD_FILENAMES` — setting that
globally would hide the 64-bit ICDs from the same container.

## Build

```bash
# Regenerate the pinned package closure from the base 25.2.2 snapshot indexes.
./tools/resolve-deps.py --repo ../base25_2_2-repo-data --output packages.lock

# Render linglong.yaml from the lock file.
./tools/gen-linglong.py

ll-builder build
ll-builder export --layer
```

`linglong.yaml` is generated: edit `packages.seed`, `packages.lock` (for
versions) or the templates in `tools/gen-linglong.py`, never the output.

## Layout

| Path | Purpose |
| --- | --- |
| `packages.seed` | Intent: the packages the payload must provide, with rationale. |
| `packages.lock` | Resolved closure: `dist`/`component` provenance header, then `name version filename sha256` per line. |
| `tools/resolve-deps.py` | Recursive i386 `Depends`/`Pre-Depends` resolver over the snapshot indexes. |
| `tools/gen-linglong.py` | Renders `linglong.yaml` (one pinned `kind: file` source per package). |
| `linglong.yaml` | Generated build manifest. |

## Provenance

The description must state where the 32-bit payload comes from, and that
claim is derived rather than typed by hand: `tools/resolve-deps.py` reads the
snapshot's own `*.Release` files (`Origin`, `Version`, suite and component from
the file names) and records the result as a `# dist:` header in
`packages.lock`. `tools/gen-linglong.py` renders it into `package.description`
and into the layer at `usr/share/org.deepin.base.compat.i386/packages.lock`, so
the manifest, the repository and an installed system all report the same
origin. Changing the snapshot only requires re-running the two tools.

### Note on `package.libs`

`org.deepin.driver.display.nvidia` sets `libs: [orig]` for the directory
holding its runtime libraries under `$PREFIX`. The field's intent is therefore
"subdirectories of `$PREFIX` that contain runtime libraries", matching its
schema description `extra ld search path` (`api/schema/v1.json`).

**In linyaps 1.14.3 that intent is not implemented**, for any version of the
field in the git history:

| Check | Result |
| --- | --- |
| `docs/pages/*/guide/building/manifests.md` | field not documented |
| `git log --all -S "extImpl->libs"` / `-S "extImpl.libs"` | empty — no reader ever existed |
| Introduced by `49c66603 feat: add extension schema` | schema + generated types only, no consumer |
| `run_context.cpp` | reads `extImpl.env` and `extImpl.deviceNodes`, never `libs` |
| `ContainerCfgBuilder::ldConf()` | emits `<ext>/lib`, `<ext>/lib/<triplet>`, `include <ext>/etc/ld.so.conf` — `libs` never enters |
| Experiment: extension with `libs: [myorig]` | `grep -c myorig /etc/ld.so.conf.d/zz_deepin-linglong-app.conf` → `0` |
| Upstream test `tools/test_linglong/steps/runtime.py:815` | declares `libs`, builds `$PREFIX/lib/smoke-ext-libs`, but asserts nothing about it |

`ldconfig` only ever reads `ld.so.conf` and its `include` directives, and
`ll-builder` never reads `linglong.yaml` at run time, so `libs` cannot
influence the cache either way.

nvidia still works because its build writes `$PREFIX/etc/ld.so.conf` and
declares `$PREFIX`-based env values — `libs: [orig]` is redundant annotation
there, not the loading mechanism. This extension relies solely on
`etc/ld.so.conf` for the same reason and omits the inert field.

## Verification

```bash
# Every shared object in the layer resolves with no missing dependency.
cd linglong/output/binary/files
D=$PWD/usr/lib/i386-linux-gnu
for f in $(find . -name '*.so*' -type f); do
  $D/ld-linux.so.2 --list "$f" 2>&1 | grep -q 'not found' && echo "BROKEN $f"
done
```

The build script additionally gates on `ldconfig` indexing both the 32-bit
loader and `libc.so.6 (libc6)` through the generated `ld.so.conf`.
