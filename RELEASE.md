# Coop Relay 0.30.2 Alpha

Unofficial Windows x64 client update by banner90 for FathersFallout Update 30. The dedicated server and network protocol are unchanged. Keep your [0.30.1 server](https://github.com/banner90/FathersFallout_banner/releases/tag/v0.30.1-alpha).

## Changes

- NPCs keep their native movement and turning bindings when control changes. The client clears its speed override before returning control to local AI.
- Combat target selection skips invalid players and avoids repeatedly requesting the same target while preserving native fights with companions.
- Remote bodies spawn at a marker near the synchronized position. Once bound, the client waits up to 1.5 seconds for the first outfit before showing the body.

## Installation

Close the game and back up your saves. Use the same client on every PC. Verify the ZIP against SHA256SUMS.txt, then replace only `Data/F4SE/Plugins/F4MPClient.dll` in an existing Update 30 installation. If your launcher copies the DLL from its `mod` folder, update that copy too. Keep your INI and existing dependencies. Check F1 for **Coop Relay 0.30.2 (modified)**.

## Known issues

Three-player testing still showed occasional spawn timeouts and cleanup of unclaimed bodies. NPC control may change repeatedly. A network interruption while downed can end the rescue wait early. After connectivity returns, use **F1 → Coop Relay → Play together → Join** to reconnect to a dedicated server. This build adds no automatic reconnection.

## Reproduce

The tagged Windows workflow runs 77 offline checks with `python -B tests/check_npc_ai.py` and builds the client using MSVC and xmake 3.1.3 in releasedbg mode with recursive submodules. Debug symbols are kept separately in Actions for 30 days.

## Credits

FathersFallout - Copyright (C) 2026 FatherLamb
F4MP - Copyright (C) 2020 Alin Octavian, Benjamin Kyd. F4MP rework by Jous99.
See LICENSE, NOTICE and LICENSES for the GPL terms, additional terms and credits. Source and submodule revisions are available from the release tag on [the fork](https://github.com/banner90/FathersFallout_banner).
