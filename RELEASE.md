# Coop Relay 0.30.1 Alpha

Unofficial Windows x64 modification by banner90, based on Update 30 (11d8a13).
Use a separate test installation and back up saves before playing.

- Client — NPC control uses the current area and pause state. Handing control back clears the old damage route. Player spawns exclude existing bodies and consume old appearance requests. Quest polling skips resets to zero.
- Server — a bounded console queue lets the network loop keep running when console output stalls. Older console lines can be dropped under load. File logging remains synchronous and independent.
- Limitations — clients can disagree while positions are still arriving. Three real game clients, animation failures and the exit crash still need verification. A blocked console can delay shutdown.

## Use

The client ZIP contains F4MPClient.dll for an existing Update 30 setup. Close the game and replace the active Data/F4SE/Plugins/F4MPClient.dll in the test installation. Keep the existing INI, F4SE, Address Library and F4SE Menu Framework. Check the F1 menu for Coop Relay 0.30.1. An upstream launcher reinstall may overwrite the plugin.

Extract the server ZIP to a separate folder. Run CoopRelayServer.exe once to create config.json, review the settings and start it again with `--dedicated` from that folder. Use the same client build on all test machines. The package excludes launcher art, game data, credentials and saves.

## Reproduce

See .github/workflows/release.yml in the tagged source. Use a recursive checkout for the client. Windows builds use MSVC, xmake releasedbg for the plugin and CMake RelWithDebInfo for the server. The client PDB and MAP are retained together as the symbols workflow artifact for 30 days.

Run `python -B tests/check_npc_ai.py` for the offline model tests. Set RELAY_BIN to the absolute server directory with the EXE and network DLL. Run `python -B tests/check_local_session.py --modified` and repeat with `--stall --overflow`. These tests start a temporary local server on a random port with a random password. Only simulated clients are used.

## Credits

FathersFallout - Copyright (C) 2026 FatherLamb
F4MP - Copyright (C) 2020 Alin Octavian, Benjamin Kyd. F4MP rework by Jous99.
See LICENSE, NOTICE and LICENSES for the GPL terms, additional terms and credits. Source and submodule revisions are available from the release tag on [the fork](https://github.com/banner90/FathersFallout_banner).
