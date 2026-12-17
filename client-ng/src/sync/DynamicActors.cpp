// FathersFallout - online co-op for Fallout 4
// Copyright (C) 2026 FatherLamb. Licensed under the GNU GPL v3 with additional terms: see LICENSE
// and NOTICE ("FathersFallout" and "FatherLamb" are reserved names; modified versions must be renamed).

#include "pch.h"
#include "sync/DynamicActors.h"
#include "sync/CoopSync.h"
#include "sync/Explosions.h"
#include "sync/Range.h"
#include "sync/Authority.h"
#include "network/NetworkClient.h"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <deque>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace F4MP::DynamicActors
{
    namespace
    {
        using Clock = std::chrono::steady_clock;

        constexpr auto kAnnounceEvery = std::chrono::seconds(5);
        constexpr auto kForgetAfter = std::chrono::seconds(15);
        // Distant NPCs are sent at 2 Hz. Allow a missed update, but not a pre-load pose.
        constexpr auto kSpawnFreshness = std::chrono::milliseconds(1500);

        struct Announce
        {
            uint32_t spawnFormId = 0;
            RE::NiPoint3 pos;
            float angleZ = 0.0f;
            Clock::time_point lastSeen;
            Clock::time_point retryAfter;
            bool reportedDead = false;
        };

        // Key for another player's runtime actor: runtime IDs are only unique per game.
        uint64_t Key(uint32_t owner, uint32_t ref) { return (static_cast<uint64_t>(owner) << 32) | ref; }

        // owner side
        struct AnnouncedHere {
            Clock::time_point at;
            RE::ObjectRefHandle handle;
            bool claimed;   // keep running our own runtime actors when area ownership changes
        };
        std::unordered_map<uint32_t, AnnouncedHere> g_lastAnnounced;
        // mirror side
        std::unordered_map<uint64_t, Announce> g_announced;       // (owner, ref) -> latest announce
        struct LocalCopy
        {
            uint32_t fid;
            RE::ObjectRefHandle handle;   // a recycled FormID must never give control of a local resident
            bool companion = false;
            bool blockQueued = false;
            Clock::time_point retryBlockAfter{};
        };
        std::unordered_map<uint64_t, LocalCopy> g_map;
        std::unordered_map<uint32_t, uint64_t> g_mappedLocal;   // local FormID -> (owner, ref)
        std::unordered_map<uint32_t, RE::ObjectRefHandle> g_suppressed;
        // Remember origin separately from control. A copy can remain in the cell after
        // its route expires, even after MarkAsDeleted or a transient form lookup failure.
        std::unordered_map<uint32_t, RE::ObjectRefHandle> g_copyOrigins;
        std::unordered_set<uint64_t> g_companionKeys;   // (owner, owner's FormID) announced as a companion
        bool g_suppress = true;

        struct InFlight
        {
            uint64_t key = 0;
            uint32_t spawnFormId = 0;
            std::unordered_set<uint32_t> before;
            Clock::time_point at;
        };
        bool g_inFlight = false;
        InFlight g_flight;

        template <class T>
        T* Lookup(uint32_t id)
        {
            auto* f = id ? RE::TESForm::GetFormByID(id) : nullptr;
            return f ? f->As<T>() : nullptr;
        }

        RE::Actor* CurrentActor(uint32_t fid, const RE::ObjectRefHandle& handle)
        {
            if (!handle) return nullptr;
            auto ref = handle.get();
            auto* actor = ref ? ref->As<RE::Actor>() : nullptr;
            return actor && !actor->IsDeleted() && actor->GetFormID() == fid && Lookup<RE::Actor>(fid) == actor ? actor : nullptr;
        }

        uint64_t MappedKey(uint32_t fid)
        {
            auto i = g_mappedLocal.find(fid);
            if (i == g_mappedLocal.end()) return 0;
            auto m = g_map.find(i->second);
            return m != g_map.end() && m->second.fid == fid && CurrentActor(fid, m->second.handle) ? i->second : 0;
        }

        bool WasCopy(uint32_t fid, const RE::TESObjectREFR* actor = nullptr)
        {
            auto it = g_copyOrigins.find(fid);
            if (it == g_copyOrigins.end()) return false;
            auto ref = it->second.get();
            if (!ref || ref->GetFormID() != fid) return false;
            // This check only prevents retransmission. Never use it to modify an actor.
            if (actor) return ref.get() == actor;
            auto* current = Lookup<RE::Actor>(fid);
            return !current || current == ref.get();
        }

        const AnnouncedHere* LastAnnouncement(RE::Actor* actor)
        {
            auto it = g_lastAnnounced.find(actor->GetFormID());
            return it != g_lastAnnounced.end() && it->second.handle.get().get() == actor ? &it->second : nullptr;
        }

        void PruneCopies()
        {
            // Forget stale identities before a new placement can reuse a local ID.
            std::erase_if(g_map, [](const auto& item) {
                const auto& copy = item.second;
                if (CurrentActor(copy.fid, copy.handle)) return false;
                g_mappedLocal.erase(copy.fid);
                return true;
            });
            auto gone = [](const auto& item) { return !CurrentActor(item.first, item.second); };
            std::erase_if(g_copyOrigins, [](const auto& item) { return !item.second.get(); });
            std::erase_if(g_suppressed, gone);
        }

        RE::PlayerCharacter* Player() { return RE::PlayerCharacter::GetSingleton(); }

        float Dist2(const RE::NiPoint3& a, const RE::NiPoint3& b)
        {
            const float dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
            return dx * dx + dy * dy + dz * dz;
        }

        // Player bodies, test dummies and our copies of others' actors: the co-op layer's, not the game's.
        bool IsCoopActor(RE::TESObjectREFR* ref)
        {
            const uint32_t fid = ref->GetFormID();
            if (GetPlayerIdForBody(fid) != 0 || WasCopy(fid, ref)) return true;
            auto* base = ref->GetObjectReference();
            const uint32_t b = base ? base->GetFormID() : 0;
            return b == 0x00000007 || b == 0x0003C62E || b == 0x0018E8F2 || b >= 0xFFF00000;
        }

        // Player bodies and test dummies are runtime actors too, but they belong to the co-op layer.
        bool IsCoopOwned(RE::TESObjectREFR* ref)
        {
            if (IsCoopActor(ref)) return true;
            // Built settlement objects that are actors (turrets): the workshop sync shares them already. As
            // "spawns" they got a second, unlinked copy on the other screen, or the copy was disabled.
            static auto* s_workshopItem = Lookup<RE::BGSKeyword>(0x00054BA6);
            return s_workshopItem && ref->GetLinkedRef(s_workshopItem) != nullptr;
        }

        template <class F>
        void ForEachRuntimeActor(float range, F&& fn)
        {
            auto* tes = RE::TES::GetSingleton();
            auto* pl = Player();
            if (!tes || !pl) return;
            tes->ForEachReferenceInRange(pl->GetPosition(), range, [&](RE::TESObjectREFR* ref) {
                if (ref && ref != static_cast<RE::TESObjectREFR*>(pl) && ref->GetFormID() >= kRuntimeIdStart &&
                    !ref->IsDeleted() && ref->As<RE::Actor>())
                    fn(ref->As<RE::Actor>());
                return RE::BSContainer::ForEachResult::kContinue;
            });
        }

        // A runtime actor's base is itself a temporary record when it came from a leveled list.
        // Walk the template chain down to a record from the master files that placeatme can use.
        uint32_t SpawnFormFor(RE::Actor* a)
        {
            // The record its face came from first: a template like WorkshopNPC picks face and sex at
            // random on every placeatme, so the other screen showed a woman where this one had a man
            //. The face record itself is a full NPC with that one look.
            if (auto* npc = a->GetNPC()) {
                if (auto* face = npc->GetRootFaceNPC(); face && face != npc && face->GetFormID() < kRuntimeIdStart && !face->IsPreset()) {
                    static int s_logged = 0;
                    if (s_logged++ < 20)
                        REX::INFO("[Dynamic] actor {:#x}: copies spawn from its face record {:#x} ({})", a->GetFormID(), face->GetFormID(),
                            face->IsFemale() ? "female" : "male");
                    return face->GetFormID();
                }
            }
            if (auto* t = a->GetTemplateActorBase(); t && t->GetFormID() < kRuntimeIdStart) return t->GetFormID();
            RE::TESForm* cur = a->GetNPC();
            for (int depth = 0; cur && depth < 8; ++depth) {
                if (cur->GetFormID() < kRuntimeIdStart) return cur->GetFormID();
                auto* npc = cur->As<RE::TESNPC>();
                cur = npc ? npc->baseTemplateForm : nullptr;
            }
            return 0;
        }

        bool MatchesSpawn(RE::Actor* actor, RE::TESForm* source)
        {
            if (!source || actor->IsDisabled()) return false;
            // A leveled spawn can have a temporary base. Check the template chain and
            // face donor as well as the direct base, just as SpawnFormFor does.
            auto* npc = actor->GetNPC();
            if (!npc) return false;
            auto* base = actor->GetObjectReference();
            auto* templ = actor->GetTemplateActorBase();
            auto* face = npc->GetRootFaceNPC();
            auto matches = [&](RE::TESForm* form) {
                if (!form) return false;
                if (base == form || templ == form || face == form) return true;
                RE::TESForm* cur = npc;
                for (int i = 0; cur && i < 8; ++i) {
                    if (cur == form) return true;
                    auto* t = cur->As<RE::TESNPC>();
                    cur = t ? t->baseTemplateForm : nullptr;
                }
                return false;
            };
            if (source->Is(RE::ENUM_FORM_ID::kNPC_)) return matches(source);
            // A list may have resolved to a concrete NPC. Don't accept an arbitrary
            // nearby runtime actor just because the announcement named a list.
            std::unordered_set<RE::TESForm*> seen;
            auto inList = [&](auto&& self, RE::TESForm* form, int depth) -> bool {
                if (!form || depth > 8) return false;
                if (matches(form)) return true;
                auto* list = form->As<RE::TESLevCharacter>();
                if (!list || !seen.insert(form).second) return false;
                for (int i = 0; list->leveledLists && i < list->baseListCount; ++i)
                    if (self(self, list->leveledLists[i].form, depth + 1)) return true;
                for (int i = 0; list->scriptAddedLists && i < list->scriptListCount; ++i)
                    if (auto* entry = list->scriptAddedLists[i]; entry && self(self, entry->form, depth + 1)) return true;
                return false;
            };
            return source->Is(RE::ENUM_FORM_ID::kLVLN) && inList(inList, source, 0);
        }

        bool ReadyToSpawn(uint64_t key, Announce& a, uint32_t space, Clock::time_point now)
        {
            // A placed companion already has a dedicated route. For an FF actor
            // the announcement alone says nothing about whether it is alive.
            if (static_cast<uint32_t>(key) < kRuntimeIdStart) return true;
            Network::NpcStateMsg state{};
            const auto since = std::max(a.lastSeen, now - kSpawnFreshness);
            if (!Network::NetworkClient::GetInstance().TryGetRemoteNpc(key, space, since, state)) return false;
            if (state.flags & Network::kNpcLifePending) return false;
            if (state.isDead) {
                if (!a.reportedDead) {
                    a.reportedDead = true;
                    static unsigned skipped = 0;
                    if (++skipped <= 30 || skipped % 100 == 0)
                        REX::INFO("[Dynamic] skipped dead spawn p{} {:#x} from {:#x}, hp {:.1f}",
                            key >> 32, static_cast<uint32_t>(key), a.spawnFormId, state.health);
                }
                return false;
            }
            // A confirmed bleedout is recoverable. Older clients can report an
            // ambiguous zero before their death flag changes, so wait for clarity.
            const bool down = (state.flags & Network::kNpcLifeKnown) && (state.flags & Network::kNpcDown);
            if (!down && !(state.health > 0.0f)) return false;
            a.reportedDead = false;
            a.pos = { state.x, state.y, state.z };
            a.angleZ = state.angleZ;
            return true;
        }

        // A copy we just placed, in the half second before it's mapped: it looked like a spawn of our own,
        // was announced and its gear sent, and the other game made a copy of the copy.
        bool IsPendingCopy(uint32_t fid)
        {
            return g_inFlight && fid >= kRuntimeIdStart && !g_flight.before.contains(fid);
        }

        RE::TESFaction* CompanionFaction()
        {
            static auto* s_faction = Lookup<RE::TESFaction>(0x00023C01);   // CurrentCompanionFaction
            return s_faction;
        }

        // A copy of someone's companion has their companion's dialogue: talking to it could start that
        // companion's scenes and quests in our game. ObjectReference.BlockActivation(true, true).
        bool BlockActivation(RE::TESObjectREFR* ref)
        {
            auto* game = RE::GameVM::GetSingleton();
            auto vm = game ? game->GetVM() : nullptr;
            if (!vm || !ref) return false;
            const auto handle = vm->GetObjectHandlePolicy().GetHandleForObject(static_cast<std::uint32_t>(ref->GetFormType()), ref);
            if (handle == vm->GetObjectHandlePolicy().EmptyHandle()) return false;
            return vm->DispatchMethodCall(handle, "ObjectReference", "BlockActivation", nullptr, true, true);
        }

        void RemoveLocal(const LocalCopy& copy)
        {
            if (auto* ref = CurrentActor(copy.fid, copy.handle)) {
                if (copy.companion)
                    REX::INFO("[Dynamic] retiring companion copy {:#x}, retaining its origin until the handle expires", copy.fid);
                ref->Disable();
                ref->SetWantsDelete(true);
                ref->MarkAsDeleted();
            }
        }
    }

    void HostAnnounce(RE::Actor* actor)
    {
        if (!actor || actor->IsDeleted() || actor->IsDisabled()) return;
        const uint32_t hostId = actor->GetFormID();
        if (hostId < kRuntimeIdStart || IsCoopOwned(actor) || IsPendingCopy(hostId)) return;
        // Not before we know where the host is: right after joining every spot looked like ours, and the
        // settlers around a guest were claimed ahead of the host's own.
        if (!Authority::HostAreaKnown()) return;
        // Claimed once, where we had the area when they appeared, and ours from then on (Authority::IOwn).
        // Only enemies used to stay ours: a settler or trader of ours stopped being announced whenever the
        // host came close, the host's copy was removed 15 s later and placed again when the area flipped
        // back.
        const auto* last = LastAnnouncement(actor);
        if (!(last && last->claimed) && !Authority::IOwnArea(actor)) return;
        const auto now = Clock::now();
        if (last && now - last->at < kAnnounceEvery) return;

        const uint32_t spawnForm = SpawnFormFor(actor);
        if (!spawnForm) return;   // nothing the others could copy: not claimed, area rules apply
        g_lastAnnounced[hostId] = { now, actor->GetHandle(), true };
        Network::CoopDynamicActorMsg msg{};
        msg.hostRefId = hostId;
        msg.spawnFormId = spawnForm;
        const auto p = actor->GetPosition();
        msg.x = p.x; msg.y = p.y; msg.z = p.z;
        msg.angleZ = actor->GetHeading();
        Network::NetworkClient::GetInstance().SendPacket(Network::MessageType::CoopDynamicActor, &msg, sizeof(msg));
    }

    bool IsOurCompanion(const RE::Actor* actor)
    {
        auto* ref = const_cast<RE::Actor*>(actor);   // the engine's getters aren't const
        if (!ref || ref == Player() || ref->IsDeleted() || ref->IsDisabled()) return false;
        // Bodies and copies of others' companions. Not the workshop rule: a companion sent to a settlement
        // keeps its workbench link and is still a companion when it comes along.
        if (IsCoopActor(ref) || IsPendingCopy(actor->GetFormID())) return false;
        auto* faction = CompanionFaction();
        return faction && ref->IsInFaction(faction);
    }

    void AnnounceCompanion(RE::Actor* actor)
    {
        if (!IsOurCompanion(actor)) return;
        const uint32_t fid = actor->GetFormID();
        const auto now = Clock::now();
        const auto* last = LastAnnouncement(actor);
        if (last && now - last->at < kAnnounceEvery) return;
        // A unique companion's own record (Piper, Dogmeat): placeatme makes a second one of them.
        const uint32_t spawnForm = SpawnFormFor(actor);
        if (!spawnForm) return;
        if (!last) {
            // An old save can contain a runtime follower without any surviving proof
            // of its origin. Do not infer ownership from a shared NPC base or FF ID.
            if (fid >= kRuntimeIdStart)
                REX::INFO("[Dynamic] runtime companion {:#x} (from {:#x}) has no known copy handle, announcing locally", fid, spawnForm);
            else
                REX::INFO("[Dynamic] our companion {:#x} is shown to the others (copies from {:#x})", fid, spawnForm);
        }
        g_lastAnnounced[fid] = { now, actor->GetHandle(), last && last->claimed };
        Network::CoopDynamicActorMsg msg{};
        msg.hostRefId = fid;   // a placed reference here (not a runtime ID): the others take it as a companion
        msg.spawnFormId = spawnForm;
        const auto p = actor->GetPosition();
        msg.x = p.x; msg.y = p.y; msg.z = p.z;
        msg.angleZ = actor->GetHeading();
        Network::NetworkClient::GetInstance().SendPacket(Network::MessageType::CoopDynamicActor, &msg, sizeof(msg));
    }

    bool IsCompanionKey(uint32_t ownerId, uint32_t ownerFormId)
    {
        const auto key = Key(ownerId, ownerFormId);
        if (g_companionKeys.contains(key)) return true;
        auto it = g_map.find(key);
        return it != g_map.end() && it->second.companion && CurrentActor(it->second.fid, it->second.handle);
    }

    void BlockActivationOf(RE::TESObjectREFR* ref) { BlockActivation(ref); }

    RE::Actor* ResolveNpc(uint32_t ownerId, uint32_t ownerFormId)
    {
        if (auto* copy = Resolve(ownerId, ownerFormId)) return copy;
        if (ownerFormId >= kRuntimeIdStart || IsCompanionKey(ownerId, ownerFormId)) return nullptr;
        return Lookup<RE::Actor>(ownerFormId);
    }

    void OnAnnounce(uint32_t ownerId, uint32_t ownerRefId, uint32_t spawnFormId, float x, float y, float z, float angleZ)
    {
        // Runtime actors are announced by their runtime ID; a placed reference is the owner's companion.
        if (ownerRefId < kRuntimeIdStart && g_companionKeys.insert(Key(ownerId, ownerRefId)).second)
            REX::INFO("[Dynamic] player {} has a companion ({:#x} there): placing a copy from {:#x}", ownerId, ownerRefId, spawnFormId);
        auto& a = g_announced[Key(ownerId, ownerRefId)];
        a.spawnFormId = spawnFormId;
        a.pos = { x, y, z };
        a.angleZ = angleZ;
        a.lastSeen = Clock::now();
    }

    RE::Actor* Resolve(uint32_t ownerId, uint32_t ownerRefId)
    {
        auto it = g_map.find(Key(ownerId, ownerRefId));
        return it == g_map.end() ? nullptr : CurrentActor(it->second.fid, it->second.handle);
    }

    void ConfirmCompanion(uint32_t ownerId, uint32_t ownerRefId, RE::Actor* copy)
    {
        // An FF announcement alone cannot tell a runtime follower from an encounter.
        // Only the owner's companion flag on a matching live route may block activation.
        const auto key = Key(ownerId, ownerRefId);
        auto it = g_map.find(key);
        if (!copy || it == g_map.end()) return;
        auto& local = it->second;
        if (local.blockQueued || Clock::now() < local.retryBlockAfter || CurrentActor(local.fid, local.handle) != copy) return;
        if (!local.companion && ownerRefId >= kRuntimeIdStart)
            REX::INFO("[Dynamic] confirmed player {} runtime companion {:#x} -> local {:#x}", ownerId, ownerRefId, local.fid);
        local.companion = true;
        local.blockQueued = BlockActivation(copy);
        if (!local.blockQueued) local.retryBlockAfter = Clock::now() + std::chrono::seconds(1);
    }

    bool IsMirrorCopy(uint32_t localFormId)
    {
        return WasCopy(localFormId) || IsPendingCopy(localFormId);
    }

    bool IsOurAnnounced(uint32_t localFormId)
    {
        auto it = g_lastAnnounced.find(localFormId);
        return it != g_lastAnnounced.end() && it->second.claimed &&
               CurrentActor(localFormId, it->second.handle) && !IsMirrorCopy(localFormId);
    }

    bool OwnerOf(uint32_t localFormId, uint32_t& ownerId, uint32_t& ownerRefId)
    {
        const auto key = MappedKey(localFormId);
        if (!key) return false;
        ownerId = static_cast<uint32_t>(key >> 32);
        ownerRefId = static_cast<uint32_t>(key);
        return true;
    }

    void ClientTick()
    {
        auto* pl = Player();
        if (!pl) return;
        const auto now = Clock::now();

        PruneCopies();

        // 1. Finish a spawn: the new actor is the runtime actor that wasn't there before. Looked for from the
        //    next frame on: placeatme puts it at our feet, and waiting a fixed half second before moving it
        //    showed every copy popping up next to the player and vanishing again.
        RE::Actor* found = nullptr;
        if (g_inFlight && now - g_flight.at > std::chrono::milliseconds(30)) {
            auto* source = RE::TESForm::GetFormByID(g_flight.spawnFormId);
            ForEachRuntimeActor(2000.0f, [&](RE::Actor* a) {
                if (!found && !g_flight.before.contains(a->GetFormID()) && !IsCoopOwned(a) && MatchesSpawn(a, source)) found = a;
            });
        }
        if (g_inFlight && (found || now - g_flight.at > std::chrono::milliseconds(500))) {
            g_inFlight = false;
            auto ann = g_announced.find(g_flight.key);
            const auto handle = found ? found->GetHandle() : RE::ObjectRefHandle{};
            if (found && ann != g_announced.end() && ann->second.spawnFormId == g_flight.spawnFormId &&
                handle && CurrentActor(found->GetFormID(), handle) == found) {
                g_copyOrigins[found->GetFormID()] = handle;
                g_lastAnnounced.erase(found->GetFormID());
                found->InitiateDoNothingPackage();
                found->StopCombat();
                found->SetPosition(ann->second.pos, true);
                found->SetHeading(ann->second.angleZ);
                g_map[g_flight.key] = { found->GetFormID(), handle };
                g_mappedLocal[found->GetFormID()] = g_flight.key;
                if (g_companionKeys.contains(g_flight.key))
                    ConfirmCompanion(static_cast<uint32_t>(g_flight.key >> 32), static_cast<uint32_t>(g_flight.key), found);
                REX::INFO("[Dynamic] player {} actor {:#x} -> local {:#x} (from {:#x})", g_flight.key >> 32,
                    static_cast<uint32_t>(g_flight.key), found->GetFormID(), ann->second.spawnFormId);
            } else if (ann != g_announced.end()) {
                ann->second.retryAfter = now + std::chrono::seconds(10);
                REX::WARN("[Dynamic] spawning a copy of player {} actor {:#x} (from {:#x}) failed; retry in 10 s",
                    g_flight.key >> 32, static_cast<uint32_t>(g_flight.key), ann->second.spawnFormId);
            }
        }

        // 2. Forget actors the host stopped announcing (died long ago, despawned, out of range).
        for (auto it = g_announced.begin(); it != g_announced.end();) {
            if (now - it->second.lastSeen > kForgetAfter) {
                if (auto m = g_map.find(it->first); m != g_map.end()) {
                    static unsigned expired = 0;
                    if (++expired <= 30 || expired % 100 == 0)
                        REX::INFO("[Dynamic] expired p{} {:#x} -> {:#x} after 15 s without an announcement",
                            it->first >> 32, static_cast<uint32_t>(it->first), m->second.fid);
                    RemoveLocal(m->second);
                    g_mappedLocal.erase(m->second.fid);
                    g_map.erase(m);
                }
                if (g_companionKeys.erase(it->first))   // dismissed, or its player left
                    REX::INFO("[Dynamic] player {}'s companion {:#x} no longer announced: copy removed", it->first >> 32,
                        static_cast<uint32_t>(it->first));
                it = g_announced.erase(it);
            } else {
                ++it;
            }
        }

        // Our own announced actors that are gone: a reused runtime ID mustn't count as ours.
        for (auto it = g_lastAnnounced.begin(); it != g_lastAnnounced.end();) {
            if (now - it->second.at > std::chrono::minutes(2) || !CurrentActor(it->first, it->second.handle))
                it = g_lastAnnounced.erase(it);
            else ++it;
        }

        // 3. Only gate new placements. A live mirror that subsequently dies
        // remains mapped for normal death handling and inventory sync.
        if (!g_inFlight && !Explosions::Transitioning()) {
            const auto space = Authority::LocalSpace();
            for (auto& [key, a] : g_announced) {
                if (g_map.contains(key) || now < a.retryAfter) continue;
                if (!ReadyToSpawn(key, a, space, now)) continue;
                if (Dist2(a.pos, pl->GetPosition()) > Range::Loaded() * Range::Loaded()) continue;
                g_flight = {};
                g_flight.key = key;
                g_flight.spawnFormId = a.spawnFormId;
                ForEachRuntimeActor(2000.0f, [&](RE::Actor* x) { g_flight.before.insert(x->GetFormID()); });
                g_flight.at = now;
                g_inFlight = true;
                char cmd[64];
                std::snprintf(cmd, sizeof(cmd), "player.placeatme %X 1", a.spawnFormId);
                RE::Console::ExecuteCommand(cmd);
                break;
            }
        }

        // 4. In areas another player owns, our own runtime actors (random encounters, scripted
        //    spawns) would duplicate theirs. Disable the ones nobody announced to us.
        static Clock::time_point s_lastSweep{};
        if (g_suppress && !g_inFlight && now - s_lastSweep > std::chrono::seconds(2)) {
            s_lastSweep = now;
            std::vector<RE::Actor*> ghosts;
            ForEachRuntimeActor(Range::Loaded(), [&](RE::Actor* a) {
                // A mod can create a legitimate runtime follower. It stays local
                // when walking into another player's area, like a placed companion.
                if (!IsCoopOwned(a) && !a->IsDisabled() && !IsOurAnnounced(a->GetFormID()) &&
                    !Authority::IOwnArea(a) && !IsOurCompanion(a))
                    ghosts.push_back(a);
            });
            for (auto* a : ghosts) {
                const auto handle = a->GetHandle();
                if (!handle || CurrentActor(a->GetFormID(), handle) != a) continue;
                a->Disable();
                if (g_suppressed.emplace(a->GetFormID(), handle).second)
                    REX::INFO("[Dynamic] disabled local-only runtime actor {:#x} (another player owns this area)", a->GetFormID());
            }
        }
    }

    bool& SuppressLocalSpawns() { return g_suppress; }
    uint32_t MappedCount() { return static_cast<uint32_t>(g_map.size()); }
    uint32_t SuppressedCount() { return static_cast<uint32_t>(g_suppressed.size()); }

    void OnGameLoaded()
    {
        // No placement started in the previous world may claim an actor from the new save.
        g_inFlight = false;
        g_flight = {};
        PruneCopies();
        // Keep valid bindings, but never start a queued placement from another save.
        std::erase_if(g_announced, [](const auto& item) {
            if (g_map.contains(item.first)) return false;
            g_companionKeys.erase(item.first);
            return true;
        });
    }

    void Reset()
    {
        for (auto& [hostId, local] : g_map) RemoveLocal(local);
        g_map.clear();
        g_mappedLocal.clear();
        g_announced.clear();
        g_companionKeys.clear();
        g_lastAnnounced.clear();
        // Our own spawns we hid while another player ran the area: back in our world.
        for (const auto& [fid, handle] : g_suppressed)
            if (auto* a = CurrentActor(fid, handle); a && a->IsDisabled()) a->Enable(false);
        g_suppressed.clear();
        // Keep weak origin records for copies whose disable/delete has not settled.
        PruneCopies();
        g_inFlight = false;
    }
}
