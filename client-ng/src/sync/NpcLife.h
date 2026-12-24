// Coop Relay - modified co-op client. See LICENSE and NOTICE.
#pragma once

#include <cstdint>

namespace RE { class Actor; }
namespace Network { struct NpcStateMsg; }

namespace F4MP::NpcLife
{
    // Game thread only. The owner classifies the engine state before it is sent.
    void Encode(RE::Actor* actor, Network::NpcStateMsg& state);
    // Moving an unloaded placed reference needs an explicit live owner state.
    bool CanPull(RE::Actor* actor, const Network::NpcStateMsg& state);
    bool MayRevive(RE::Actor* actor, const Network::NpcStateMsg& state);

    // Return true only when the regular movement and combat mirror may run.
    bool Update(RE::Actor* actor, uint32_t owner, uint32_t source, const Network::NpcStateMsg& state, bool allowPose = true);
    bool Paused(RE::Actor* actor);
    void Release(uint32_t local);
    // A missing state packet ends ordinary AI and hit routing immediately. Only
    // a pose we applied to a confirmed dead remote copy can outlive that handoff.
    bool HoldForGap(RE::Actor* actor);
    void PruneGaps(bool allowPose);
    bool HasHeldPose();
    void BeforeSave();
    void Clear(bool afterLoad);
}
