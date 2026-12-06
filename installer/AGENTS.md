# OpenWrt Tools development

- This directory contains the Go installer (engine, command line and Gio graphical interface), the Python backend kept as the conformance reference until G5, adapters and the boot codec the installer uses. It contains no device kernel/rootfs or user NV. The differential OTA, Diff Studio, release index and Android app were removed in Fusion phase F.
- Preserve the E5 and MU300 adapter boundaries. E5 working-NV preservation and typed original-NV recovery must never run on MU300. Both families support eMMC/UFS; keep their existing identity algorithms and saved-record semantics.
- Do not replace one family's code with the other family's implementation to satisfy a missing input. Select family from the validated package. No fastboot; retain dd + binary ADB transfers and current boot-slot handling.
- Hardware access is read-only unless the user authorizes the particular deployment/acceptance action. Do not terminate or reinstall a control App running an installation. Offline tests are not hardware validation.
- Runtime assets are versioned under runtime/. Builds must not read a neighbouring firmware tree to obtain a missing helper. Optional firmware-source integration tests use OPENWRT_E5_SOURCE / OPENWRT_MU300_SOURCE explicitly.
- Read docs/BUILD.zh-CN.md before a build. Reuse this machine's existing Go/Python caches and the registered build workspace. Do not clone kernels, duplicate rootfs, migrate to C:, or create timestamped build trees.
- Use the firmware repository's version-controlled tools/build-release.py run entry. Logs/status stay under out/. No ad-hoc release workers.
- Private signing keys/configuration remain outside Git. Never include them, local.properties, device logs, private installation records, or cache directories in a commit or release.
- This directory is part of MU300 Fusion. It was forked from openwrt-tools, which E5 also uses; port E5 fixes by hand after review and keep their authors. Do not mirror source directories or reintroduce a submodule.
