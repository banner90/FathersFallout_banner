// FathersFallout - online co-op for Fallout 4
// Copyright (C) 2026 FatherLamb. Licensed under the GNU GPL v3 with additional terms: see LICENSE
// and NOTICE ("FathersFallout" and "FatherLamb" are reserved names; modified versions must be renamed).

#pragma once

#include <string_view>

// When the game crashes, the faulting module + offset and the call stack go to the end of
// FathersFallout.log (so the launcher's SHARE LOG carries them). Chains to any crash handler
// installed before us (Buffout 4 etc.).
namespace F4MP::CrashLog
{
    void Install();
    // Puts our unhandled-exception filter back in front if something replaced it since Install.
    void Reassert();
    // Call before F4SE::Init truncates Coop Relay.log. Keep the previous two runs and their
    // optional FathersFallout crash reports. Pass the return value as InitInfo::log so an
    // inaccessible file cannot cause startup to fail or a new run to overwrite old evidence.
    bool KeepPreviousLog(std::string_view saveFolder) noexcept;
    // Once a frame: notices the player quitting, so a fault in the game's own teardown is logged as
    // "closed while quitting" instead of a crash.
    void NoteFrame();
    // On every save (kPreSaveGame): a save from the pause menu is how Quit starts.
    void NoteSave();
    // On every loaded game: quitting to the main menu and loading again ends the "closing" state.
    void NoteGameLoaded();
}
