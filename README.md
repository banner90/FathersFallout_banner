# Coop Relay 0.30.8 test branch

Unofficial modified Windows x64 client by banner90. For the published 0.30.3 Alpha, see the [release guide](RELEASE.md).

Use the **same test build on every PC** with the [0.30.1 dedicated server](https://github.com/banner90/FathersFallout_banner/releases/tag/v0.30.1-alpha). Container messages now identify the request and recipient. Older clients can still apply another player's reply. The server relays these messages unchanged and the NPC state packet remains 36 bytes. Back up the save and its matching .f4se file. Keep the DLL in the launcher’s mod folder and in Data/F4SE/Plugins identical. Check F1 for **Coop Relay 0.30.8 (modified, test)**.

Use a separate test save from before the problem. The client cannot restore lost buildings or repair an existing save that points to a deleted power armor frame.

- Loot a corpse in quick succession, close and reopen it, and check both inventories and the [Loot] records. Taking or depositing an item invalidates pending replies. The server still cannot arbitrate simultaneous pickups by two players.
- Approach a fight in progress, then return after it ends. A new runtime NPC copy waits for current life information from its owner. Late arrivals may miss corpses that were already dead. A copy seen alive can still die locally.
- Recruit or dismiss a companion while another player has their own follower. Rejoin and compare both parties. Each player must complete the filtered recruitment and dismissal stages locally, including any story actions in those stages. Existing changes to a save remain in place.
- Approach a player who has already entered power armor. Re-enter the area and check the ordinary outfit on their mirror. The client uses their last compatible clothing for slot 33, or a Vault 111 suit if none is known. Check [Body] PA outfit. Leave the frame and change clothes again.
- Take a companion out of range for over 15 seconds, return and compare [Dynamic] source and local IDs on both machines. Known mirror actors should never become local companions. Restarting the game loses runtime identity. This build does not remove unverified copies from old saves.
- Change your companion’s ordinary clothes without switching weapons. Then take the clothes back and switch only the weapon. Compare [NpcGear] on both PCs. A weapon change alone should leave the outfit alone. The receiving client verifies clothing and limits further repairs to two attempts per snapshot. A power armor snapshot preserves existing clothing. Frame visuals and weapon modifications can still differ.
- During combat and after changing areas, check that native animations continue. The extra spine adjustment is off by default to avoid a crash during scene updates. Upper-body aim may look flatter. The test bridge can still enable this experimental adjustment.
- Travel to the host and change interiors. After a load or a long client stall, wait for the scene to settle. Check both players' health and compare the [Explosions] records in Coop Relay.log. New events should replay at the verified position. The client skips events older than 750 ms, events in the first three seconds after a transition, unverified placements, and events beyond the 6,000-unit scan radius. Some distant or delayed effects may therefore be absent. Local damage still applies.
- Travel to the host and compare the arrival message with your actual position. If the world change or final move fails, the client cancels the trip after the scene settles. Check a burst of explosions after travel. Up to four independent markers can position events while slower placements wait. Rejoin after a disconnect and verify that the previous trip stays cancelled. Check [Network] and [Travel] in both clients' logs.
- Open a different workshop, travel back and compare the original structures and wires. The client only sends a removal after seeing the same live reference in the current workshop and then seeing it marked deleted. Storage and temporary disabling can leave copies on other PCs. Recipients wait for a 500 ms gap, check the sender’s position and ignore batches of more than eight removals per sender. Rapid legitimate edits may need manual reconciliation. Check [Workshop] on both PCs.
- Enter and exit a real power armor frame locally. Teammates may appear in ordinary clothing. Their mirrored bodies no longer create usable frames or leave parked replicas behind.
- Load another save and reconnect. Check that pending workshop edits and NPC equipment from the previous save are gone.
- Compare both clients’ [NpcLife] messages by source reference and player ID. On a brief state gap, a protected copy of a confirmed dead NPC can keep its downed pose for up to 15 more seconds. Test recovery, travel, disconnect and save/load. A downed pose may still lack corpse interaction.
- In a settlement, check [Workshop] for isolated legacy links. Test a settler, a worker assignment, a wall and a buildable turret. Old links are retained in BLDS. This build does not merge similar actors or remove existing copies. Actor builds without a recognized turret recipe are skipped.
- Join, approach and fast-travel together. Check [Body] for applied equipment, a confirmed empty outfit or a timeout. A missing outfit can delay display by up to 6.5 seconds after the model loads. A timeout may still show the default appearance.

Offline regression tests cover these state transitions. Multiplayer animation, clothing and settlement behavior still need in-game verification.

FathersFallout - Copyright (C) 2026 FatherLamb

F4MP - Copyright (C) 2020 Alin Octavian, Benjamin Kyd. F4MP rework by Jous99.

## Upstream README

**Online co-op for Fallout 4** - by FatherLamb (YouTube: FatherLamb)

Play Fallout 4 together: each player uses their own character and save, and everyone shares the
host's world - NPCs, enemies, quests, settlements, loot, doors and builds.

> **Alpha.** Expect bugs and back up your saves (`Documents\My Games\Fallout4\Saves`) before playing.

## Download

Get the latest build from the **[Releases](https://github.com/FLHNM/FathersFallout/releases)** page. Unzip it, run
`FathersFallout.exe` and follow `README - START HERE.txt` - it covers installing, hosting,
joining through Steam (no IP needed) or by IP (GOG), known issues and how to report bugs.

**Requirements:** Fallout 4 1.11.240 with all 6 DLC, plus three free tools from their own authors:
[F4SE](https://f4se.silverlock.org/),
[Address Library for F4SE Plugins](https://www.nexusmods.com/fallout4/mods/47327) and
[F4SE Menu Framework](https://www.nexusmods.com/fallout4/mods/105090)
(the launcher checks for them and links to each).

## Guides

- **[Player guide](docs/PLAYER_GUIDE.md)** - install, host, join through Steam or by IP, in-game menu
- **[Known issues & what's being worked on](docs/KNOWN_ISSUES.md)**
- **[FAQ](docs/FAQ.md)** - is it safe, Windows warnings, saves, mods, Steam join problems

## Is it safe?

The launcher isn't signed with a paid certificate, so Windows SmartScreen may say
*"Windows protected your PC"* - click **More info → Run anyway**. All the code is right here to
read, each release lists SHA-256 checksums so you can check your download, and the
[FAQ](docs/FAQ.md#is-it-safe) lists exactly what the launcher touches.

## Found a bug?

Right after playing, press **[ SHARE LOG ]** in the launcher: it saves your co-op log to the Desktop
with personal details (IP addresses, Steam IDs, your Windows user name) removed and opens the
[bug report form](https://github.com/FLHNM/FathersFallout/issues/new?template=bug_report.yml) -
drag the file in. Logs from both players help the most.

## What's shared

Movement and animations, weapons and armor (with their mods), power armor, sitting and lying on
furniture (players and NPCs, including NPCs cooking or eating at a campfire), NPC idle animations,
shooting and melee - aimed where each player really aims - damage (including between players),
enemies and NPCs, deaths, explosions, doors and switches, dropped items, containers, building / moving / scrapping in
workshops, power wires, settlers' jobs, quest progress (every stage, from the host and the guests), time of day and
weather. Plus **proximity voice chat**: hold **N** to talk to the players around you.

## Building from source

The source is here as the GPL requires. You don't need it to play - use the Releases.

| Part | Folder | Build |
| --- | --- | --- |
| Game plugin (F4SE DLL) | `client-ng/` | [xmake](https://xmake.io): `cd client-ng && xmake` (uses [CommonLibF4](https://github.com/libxse/commonlibf4), a git submodule: clone with `--recursive`) |
| Co-op server | `server/` | `setup_deps.bat` once (builds GameNetworkingSockets, spdlog... with vcpkg), then `build_server.bat` |
| Launcher | `tools/launcher/` | `build.bat` (the .NET Framework compiler that ships with Windows) |

Requires Visual Studio 2022 with the C++ desktop workload.

## License

FathersFallout - Copyright (C) 2026 FatherLamb.

The code is free software under the **GNU GPL v3** with additional terms (GPL section 7) - see
[LICENSE](LICENSE) and [NOTICE](NOTICE). In short: keep the credits, and a modified version must be
clearly marked as modified and must not use the names "FathersFallout" or "FatherLamb".

The logo, icon and other artwork in `tools/launcher/art/` are **not** covered by the GPL and may
not be reused without permission (see [tools/launcher/art/README.txt](tools/launcher/art/README.txt)).

## Credits

- F4MP - Copyright (C) 2020 Alin Octavian, Benjamin Kyd (GPL v3): the original server and design.
- [Jous99's F4MP rework](https://github.com/Jous99/F4MP) (public domain).
- [CommonLibF4](https://github.com/libxse/commonlibf4) (GPL v3), Valve's GameNetworkingSockets
  (BSD 3-Clause), Protocol Buffers, Abseil, OpenSSL, spdlog, fmt, nlohmann/json, Dear ImGui (via F4SE Menu Framework).
- Steam joining uses Valve's Steam networking through the game's own Steam client.

Fallout 4 is a trademark of Bethesda Softworks LLC. FathersFallout is a free fan-made mod, not
affiliated with or endorsed by Bethesda Softworks or ZeniMax Media.
