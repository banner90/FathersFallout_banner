# Coop Relay 0.30.3 Alpha

Unofficial Windows x64 client update by banner90 for FathersFallout Update 30. Install the **0.30.3 client** on every player’s PC. Dedicated servers stay on [0.30.1 Alpha](https://github.com/banner90/FathersFallout_banner/releases/tag/v0.30.1-alpha). The protocol is unchanged. You can skip earlier client updates.

## Installation

1. Close the game and back up your saves and current DLL.
2. Download `CoopRelay-0.30.3-client-win64.zip` and verify it against `SHA256SUMS.txt`.
3. In an existing Update 30 installation, replace `Data/F4SE/Plugins/F4MPClient.dll`. If the launcher updates the plugin on launch, also replace its `mod/F4MPClient.dll`. Keep your INI and other dependencies.
4. Check F1 for **Coop Relay 0.30.3 (modified, test)**. This Alpha ships the tested DLL unchanged. If you already use that build, no replacement is needed.

## Changes

- A newly spawned teammate can reuse the FormID of a removed body. The client tracks the old reference by its weak handle.
- In campaign co-op, losing teammate positions or the connection preserves the remaining time on an active 90-second rescue window. Use F1 to rejoin the same server manually. A guest can respawn at a reachable host. If the timer expires without a valid destination, the last save loads. Leaving manually or loading a save ends the wait.
- The F4SE log folder keeps the current and two previous sessions. Match each Coop Relay log with any FathersFallout crash report by the session identifier. If a locked file prevents rotation, the current run skips file logging to preserve the previous records.

## Known issues

Some mirrored settlers still fall and stand up repeatedly. Duplicate companions, occasional player model issues and NPC combat behavior remain under investigation. The logging changes help investigate crashes. The reported game crash remains unresolved.

## Build and verification

[Windows build and regression tests](https://github.com/banner90/FathersFallout_banner/actions/runs/49271302831) passed on commit `71d39af`. The build used MSVC and xmake 3.1.3 in releasedbg mode. The release workflow verifies the original DLL before packaging. Debug symbols are stored separately in Actions for 30 days.

DLL SHA-256 is `a3249cd3fb8e7171537ac08a546c3fdf77d393a894b6568dbd49d47638d9b5a8`.

## Credits

FathersFallout - Copyright (C) 2026 FatherLamb
F4MP - Copyright (C) 2020 Alin Octavian, Benjamin Kyd. F4MP rework by Jous99.
See LICENSE, NOTICE and LICENSES for the GPL terms, additional terms and credits. Source and submodule revisions are available from the release tag on [the fork](https://github.com/banner90/FathersFallout_banner).
