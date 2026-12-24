// Coop Relay - modified co-op client. See LICENSE and NOTICE.
#include "pch.h"
#include "sync/NpcLife.h"

#include "network/NetworkClient.h"
#include "sync/Activity.h"
#include "sync/CoopSync.h"
#include "sync/DynamicActors.h"
#include "sync/GraphOverride.h"

#include <chrono>
#include <cmath>
#include <unordered_map>

namespace F4MP::NpcLife
{
    namespace
    {
        using namespace std::chrono_literals;
        using Clock = std::chrono::steady_clock;
        using Life = RE::ACTOR_LIFE_STATE;
        using Flag = RE::Actor::BOOL_FLAGS;
        enum class Report { Up, Down, Dead, Pending, LegacyDead };

        Life Local(RE::Actor* actor) { return static_cast<Life>(actor->lifeState); }
        bool Down(Life life) { return life == Life::kEssentialDown || life == Life::kBleedout; }

        Report Read(const Network::NpcStateMsg& s)
        {
            if (s.flags & Network::kNpcLifeKnown) {
                if (s.flags & Network::kNpcLifePending) return Report::Pending;
                if (s.flags & Network::kNpcDown) return Report::Down;
                if (s.isDead) return Report::Dead;
            } else if (s.isDead) {
                // A 0.30.3 sender can also set this bit for a recoverable bleedout.
                return Report::LegacyDead;
            }
            return std::isfinite(s.health) && s.health > 0.0f ? Report::Up : Report::Pending;
        }

        struct Mirror
        {
            RE::ObjectRefHandle handle;
            uint32_t owner{}, source{};
            Report last{Report::Pending};
            bool initialized{}, paused{}, held{}, setNoRecovery{}, placedPose{};
            unsigned attempts{}, moves{};
            Clock::time_point nextAttempt{}, nextMove{}, deadSince{}, nextRevive{}, nextCalm{};
            Clock::time_point gapSince{};
        };
        std::unordered_map<uint32_t, Mirror> mirrors;

        bool SameCopy(RE::Actor* actor, const Mirror& m)
        {
            uint32_t owner{}, source{};
            return actor->GetFormID() >= DynamicActors::kRuntimeIdStart &&
                   DynamicActors::OwnerOf(actor->GetFormID(), owner, source) &&
                   owner == m.owner && source == m.source && !DynamicActors::IsOurCompanion(actor);
        }

        bool Guarded(RE::Actor* actor)
        {
            auto* base = actor->GetNPC();
            return actor->boolFlags.any(Flag::kEssential) || actor->boolFlags.any(Flag::kProtected) ||
                   (base && (base->IsEssential() || base->IsProtected()));
        }

        bool ValidGapPose(RE::Actor* actor, const Mirror& m)
        {
            return m.last == Report::Dead && m.held && m.placedPose &&
                   m.source >= DynamicActors::kRuntimeIdStart && actor && m.handle.get().get() == actor &&
                   !actor->IsDeleted() && !actor->IsDisabled() && actor->Get3D() &&
                   Local(actor) == Life::kEssentialDown && Guarded(actor) && SameCopy(actor, m) &&
                   DynamicActors::Resolve(m.owner, m.source) == actor;
        }

        void EndGap(uint32_t id, Mirror& m, const char* reason)
        {
            if (m.gapSince == Clock::time_point{}) return;
            const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - m.gapSince).count();
            REX::INFO("[NpcLife] p{} {:#x} -> {:#x} pose gap ended after {} ms ({})", m.owner, m.source, id, ms, reason);
            m.gapSince = {};
        }

        // Only a generated remote actor may be held. Do not modify a template,
        // protection/quest flags, the player's follower or a placed reference.
        void Hold(RE::Actor* actor, Mirror& m)
        {
            if (m.held || !SameCopy(actor, m)) return;
            const auto life = Local(actor);
            if (!Down(life) && life != Life::kAlive) return;
            if (life == Life::kAlive && (actor->IsDead(false) || Activity::SeatOf(actor))) return;
            m.held = true;
            m.setNoRecovery = !actor->boolFlags.any(Flag::kNoBleedoutRecovery);
            if (m.setNoRecovery) actor->boolFlags.set(Flag::kNoBleedoutRecovery);
            if (life == Life::kAlive) {
                GraphOverride::AllowIdles(actor->GetFormID(), 350);
                actor->SetLifeState(Life::kEssentialDown);
                m.placedPose = Local(actor) == Life::kEssentialDown;
            }
            REX::INFO("[NpcLife] p{} {:#x} -> {:#x} held protected copy life {} -> {}, applied pose {}",
                m.owner, m.source, actor->GetFormID(), static_cast<int>(life), static_cast<int>(Local(actor)), m.placedPose);
        }

        void LetGo(Mirror& m)
        {
            if (!m.held) return;
            auto ref = m.handle.get();
            auto* actor = ref ? ref->As<RE::Actor>() : nullptr;
            if (actor && !actor->IsDeleted()) {
                if (m.setNoRecovery) actor->boolFlags.reset(Flag::kNoBleedoutRecovery);
                // Restore only the exact pose we applied. A new bleedout or death belongs to the engine.
                if (m.placedPose && Local(actor) == Life::kEssentialDown && !actor->IsDisabled() && actor->Get3D()) {
                    if (auto* avs = RE::ActorValue::GetSingleton(); avs && avs->health) {
                        const float hp = actor->GetActorValue(*avs->health);
                        if (hp < 1.0f) actor->RestoreActorValue(*avs->health, 1.0f - hp);
                        GraphOverride::AllowIdles(actor->GetFormID(), 350);
                        actor->SetLifeState(Life::kAlive);
                    }
                }
            }
            m.held = m.setNoRecovery = m.placedPose = false;
        }

        // Keep the previous two position corrections, exclusively for confirmed corpses.
        void MatchCorpse(RE::Actor* actor, Mirror& m, const Network::NpcStateMsg& s, Clock::time_point now)
        {
            if (m.moves >= 2 || s.speed >= 5.0f || now < m.nextMove) return;
            m.nextMove = now + 5s;
            const auto p = actor->GetPosition();
            const float dx = s.x - p.x, dy = s.y - p.y, dz = s.z - p.z;
            const float d2 = dx * dx + dy * dy + dz * dz;
            if (std::isfinite(d2) && d2 > 200.0f * 200.0f) {
                ++m.moves;
                actor->SetPosition(RE::NiPoint3{ s.x, s.y, s.z + 30.0f }, true);
                REX::INFO("[World] NPC {:#x}'s corpse lay {:.0f} u from where player {} sees it: moved there",
                    actor->GetFormID(), std::sqrt(d2), m.owner);
            }
        }
    }

    void Encode(RE::Actor* actor, Network::NpcStateMsg& s)
    {
        const Life life = Local(actor);
        s.flags &= ~(Network::kNpcDown | Network::kNpcLifePending);
        s.flags |= Network::kNpcLifeKnown;
        s.isDead = life == Life::kDead;
        if (Down(life)) s.flags |= Network::kNpcDown;
        else if (!s.isDead && (life != Life::kAlive || actor->IsDead(false) || !(s.health > 0.0f)))
            s.flags |= Network::kNpcLifePending;
        // Do not send a lethal health delta to a client that predates the new flags.
        if ((s.flags & (Network::kNpcDown | Network::kNpcLifePending)) && s.health < 1.0f) s.health = 1.0f;
    }

    bool CanPull(RE::Actor* actor, const Network::NpcStateMsg& s)
    {
        // Health can remain positive after death. A legacy packet does not
        // distinguish an unconscious actor from a live one. Leave both in place.
        if (!actor || actor->IsDeleted() || !(s.flags & Network::kNpcLifeKnown) || Read(s) != Report::Up)
            return false;
        if (!std::isfinite(s.x) || !std::isfinite(s.y) || !std::isfinite(s.z)) return false;
        const auto life = Local(actor);
        return life == Life::kDead || (life == Life::kAlive && !actor->IsDead(false));
    }

    bool MayRevive(RE::Actor* actor, const Network::NpcStateMsg& s)
    {
        return Local(actor) == Life::kDead && Read(s) == Report::Up;
    }

    bool Paused(RE::Actor* actor)
    {
        if (!actor) return false;
        auto i = mirrors.find(actor->GetFormID());
        return i != mirrors.end() && i->second.paused && i->second.handle.get().get() == actor;
    }

    void Release(uint32_t local)
    {
        if (auto it = mirrors.find(local); it != mirrors.end()) {
            EndGap(local, it->second, "released");
            LetGo(it->second);
            mirrors.erase(it);
        }
    }

    bool HoldForGap(RE::Actor* actor)
    {
        if (!actor) return false;
        const auto id = actor->GetFormID();
        auto it = mirrors.find(id);
        if (it == mirrors.end() || !ValidGapPose(actor, it->second)) return false;
        auto& m = it->second;
        if (m.gapSince == Clock::time_point{}) {
            m.gapSince = Clock::now();
            REX::INFO("[NpcLife] p{} {:#x} -> {:#x} missing state, retaining protected death pose", m.owner, m.source, id);
        }
        return true;
    }

    void PruneGaps(bool allowPose)
    {
        // NpcState expires after 3 s. A copy has a separate lifetime, extended
        // by spawn announcements. Bound this grace even if those keep coming.
        const auto now = Clock::now();
        for (auto it = mirrors.begin(); it != mirrors.end();) {
            auto& m = it->second;
            if (m.gapSince == Clock::time_point{}) { ++it; continue; }
            auto ref = m.handle.get();
            auto* actor = ref ? ref->As<RE::Actor>() : nullptr;
            const char* reason = !allowPose ? "pose disabled" :
                                 !ValidGapPose(actor, m) ? "copy or pose changed" :
                                 now - m.gapSince >= 15s ? "grace expired" : nullptr;
            if (!reason) { ++it; continue; }
            EndGap(it->first, m, reason);
            LetGo(m);
            it = mirrors.erase(it);
        }
    }

    bool HasHeldPose()
    {
        for (const auto& [_, m] : mirrors)
            if (m.held) return true;
        return false;
    }

    void BeforeSave()
    {
        for (auto it = mirrors.begin(); it != mirrors.end();) {
            auto& m = it->second;
            LetGo(m);
            if (m.gapSince == Clock::time_point{}) { ++it; continue; }
            EndGap(it->first, m, "before save or travel");
            it = mirrors.erase(it);
        }
    }

    void Clear(bool afterLoad)
    {
        for (auto& [id, m] : mirrors) {
            EndGap(id, m, afterLoad ? "loaded save" : "session ended");
            if (!afterLoad) LetGo(m);  // never apply pre-load handles to a different save
        }
        mirrors.clear();
    }

    bool Update(RE::Actor* actor, uint32_t owner, uint32_t source, const Network::NpcStateMsg& s, bool allowPose)
    {
        const auto now = Clock::now();
        const uint32_t id = actor->GetFormID();
        auto& m = mirrors[id];
        if (!m.initialized || m.owner != owner || m.source != source || m.handle.get().get() != actor) {
            if (m.initialized) {
                EndGap(id, m, "identity changed");
                LetGo(m);
                Coop::ReleaseNpcMirror(id);
            }
            m = {};
            m.handle = actor->GetHandle();
            if (!m.handle) return false;
            m.owner = owner;
            m.source = source;
        }

        const auto report = Read(s);
        if (m.gapSince != Clock::time_point{}) {
            EndGap(id, m, report == Report::Dead ? "same death resumed" : "state changed");
            if (!allowPose || !ValidGapPose(actor, m) || report == Report::Pending)
                LetGo(m);
        }
        const auto life = Local(actor);
        const bool change = !m.initialized || report != m.last;
        if (change && (report != Report::Up || m.initialized)) {
            auto target = actor->currentCombatTarget.get();
            REX::INFO("[NpcLife] p{} {:#x} -> {:#x} flags {:#x} dead {} hp {:.1f}, here life {} hp {:.1f} target {:#x}",
                owner, source, id, s.flags, s.isDead, s.health, static_cast<int>(life), Coop::GetHealth(actor),
                target ? target->GetFormID() : 0u);
        }
        m.initialized = true;
        m.last = report;
        if (change) {
            m.deadSince = {};
            if (report == Report::Up) {
                m.attempts = m.moves = 0;
                m.nextAttempt = {};
                LetGo(m);
            } else {
                // Stale local hit records must not turn a later recovery into a finishing blow.
                Coop::ReleaseNpcMirror(id);
                m.nextMove = now + 5s;
            }
        }

        if (report == Report::Up) {
            // The owner is still up while our copy really died. Leave time for a local
            // killing blow to reach the owner. A recoverable down never enters this path.
            if (MayRevive(actor, s)) {
                if (m.deadSince == Clock::time_point{}) m.deadSince = now;
                else if (now - m.deadSince > 3s && now >= m.nextRevive) {
                    m.nextRevive = now + 15s;
                    actor->Resurrect(false, true);
                    actor->InitiateDoNothingPackage();
                    REX::INFO("[World] NPC {:#x} is alive in player {}'s game: revived here", id, owner);
                }
            } else m.deadSince = {};

            if (Local(actor) == Life::kAlive || Local(actor) == Life::kDead)
                Coop::ApplyNpcHealth(actor, owner, source, s.health);
            m.paused = Local(actor) != Life::kAlive || actor->IsDead(false);
            return !m.paused;
        }

        m.paused = true;
        if (life == Life::kDead) {
            LetGo(m);
            if (report == Report::Dead || report == Report::LegacyDead) MatchCorpse(actor, m, s, now);
            return false;
        }
        if (life != Life::kAlive && !Down(life)) return false;
        if (actor->IsInCombat() && now >= m.nextCalm) {
            m.nextCalm = now + 1s;
            actor->StopCombat();
        }
        if (report == Report::Pending) return false;

        const bool guarded = Guarded(actor);
        if (report == Report::Down || guarded || Down(life)) {
            // A kill without an attacker may only knock a protected settler down. Never
            // loop that kill or lift protection. Hold only the generated copy, even if
            // a legacy owner reports its bleedout as death.
            if (guarded && allowPose) Hold(actor, m);
            return false;
        }
        if (m.held || actor->IsDead(false) || m.attempts >= 3 || now < m.nextAttempt) return false;
        // A normal remote death can fail during streaming. Retry on a bounded schedule.
        m.nextAttempt = now + 2s;
        ++m.attempts;
        if (Activity::SeatOf(actor)) Activity::Unseat(actor);
        actor->KillImpl(nullptr, 0.0f, true, false);
        REX::INFO("[NpcLife] p{} {:#x} -> {:#x} death attempt {} life {} -> {} hp {:.1f}",
            owner, source, id, m.attempts, static_cast<int>(life), static_cast<int>(Local(actor)), Coop::GetHealth(actor));
        return false;
    }
}
