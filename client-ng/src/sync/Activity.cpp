// FathersFallout - online co-op for Fallout 4
// Copyright (C) 2026 FatherLamb. Licensed under the GNU GPL v3 with additional terms: see LICENSE
// and NOTICE ("FathersFallout" and "FatherLamb" are reserved names; modified versions must be renamed).

#include "pch.h"
#include "sync/Activity.h"
#include "sync/Authority.h"
#include "sync/CoopSync.h"
#include "sync/DynamicActors.h"
#include "sync/GraphOverride.h"
#include "sync/Workshop.h"
#include "network/NetworkClient.h"
#include "sync/CallHooks.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <mutex>
#include <unordered_map>
#include <vector>

namespace F4MP::Activity
{
    using namespace Network;
    using Clock = std::chrono::steady_clock;

    namespace
    {
        constexpr uint32_t kRuntimeIdStart = 0xFF000000;
        template <class T>
        T* Lookup(uint32_t a_fid)
        {
            auto* f = a_fid ? RE::TESForm::GetFormByID(a_fid) : nullptr;
            return f ? f->As<T>() : nullptr;
        }

        template <class T>
        void Send(MessageType a_type, const T& a_msg)
        {
            NetworkClient::GetInstance().SendPacket(a_type, &a_msg, sizeof(T));
        }

        bool Usable(RE::Actor* a) { return a && a->Get3D() && !a->IsDisabled() && !a->IsDead(false); }

        // ---- idles the game starts: every call to AIProcess::SetupSpecialIdle ----
        // middleHigh->currentIdle is set only for an instant while an idle starts: the 3/s check read 0 nearly
        // always.
        // The game's own calls (sandbox, idle markers, scenes; AI threads too) go through hooked call sites.
        struct Played { uint32_t idle = 0; uint32_t seq = 0; Clock::time_point at{}; };
        std::mutex g_playedLock;
        std::unordered_map<uint32_t, Played> g_played;   // actor FormID -> the last idle its game started
        std::atomic<int> g_playedLogged{ 0 };

        using SetupSpecialIdleFn = bool (*)(RE::AIProcess*, RE::Actor&, RE::DEFAULT_OBJECT, RE::TESIdleForm*, bool, RE::TESObjectREFR*);
        REL::Relocation<SetupSpecialIdleFn> g_setupSpecialIdle{ RE::ID::AIProcess::SetupSpecialIdle };

        bool SetupSpecialIdleHook(RE::AIProcess* a_proc, RE::Actor& a_actor, RE::DEFAULT_OBJECT a_do, RE::TESIdleForm* a_idle,
            bool a_test, RE::TESObjectREFR* a_target)
        {
            const bool ok = g_setupSpecialIdle(a_proc, a_actor, a_do, a_idle, a_test, a_target);
            if (ok && a_idle && a_idle->GetFormID() < 0xFF000000) {
                const uint32_t fid = a_actor.GetFormID();
                {
                    std::lock_guard l(g_playedLock);
                    auto& p = g_played[fid];
                    p.idle = a_idle->GetFormID();
                    ++p.seq;
                    p.at = Clock::now();
                    if (g_played.size() > 1024) g_played.clear();
                }
                if (g_playedLogged.fetch_add(1, std::memory_order_relaxed) < 120)
                    REX::INFO("[Activity] {:#x} started idle {:#x} ({})", fid, a_idle->GetFormID(), a_idle->GetFormEditorID());
            }
            return ok;
        }

        void InstallIdleHook()
        {
            std::size_t found = 0;
            const auto n = HookAllCalls(g_setupSpecialIdle.address(), SetupSpecialIdleHook, 48, &found);
            REX::INFO("[Activity] idle starts hooked at {} of {} call site(s)", n, found);
        }

        // ---- NPCs this game runs: what each was last said to be doing ----
        struct Sent { uint32_t seatOwner = 0, seatRef = 0, marker = 0, idle = 0, idleSeq = 0; Clock::time_point at{}; RE::NiPoint3 idlePos{}; };
        std::unordered_map<uint32_t, Sent> g_sent;   // our FormID -> last sent

        // ---- NPCs mirrored here: what their owner's copy is doing, and what we did about it ----
        struct Want
        {
            uint32_t owner = 0;
            uint32_t seat = 0, marker = 0;   // local furniture FormID (0 = none)
            uint32_t idle = 0, idleSeq = 0;
            Clock::time_point at{};          // last message
            uint32_t seated = 0;             // furniture we put it on
            int tries = 0;
            Clock::time_point nextTry{};
            uint32_t idlePlayed = 0, idleSeqPlayed = 0;
        };
        std::unordered_map<uint32_t, Want> g_want;   // local FormID -> wanted

        // Power armor is status only. Never create furniture for a remote body:
        // the engine can let the local player start using it before a script blocks activation.
        struct Armor { bool in = false; std::vector<uint32_t> pieces; };
        Armor g_myArmor;
        Clock::time_point g_myArmorSent{};
        std::unordered_map<uint32_t, Armor> g_reportedArmor;  // diagnostics only

        struct FrameStatus {
            uint32_t occupied = 0, current = 0, interaction = 0;
            bool in = false;
            bool operator==(const FrameStatus&) const = default;
        };
        FrameStatus g_localFrame;
        RE::ObjectRefHandle g_wornFrame;

        RE::BGSKeyword* ArmorKeyword() { return RE::PowerArmor::GetArmorKeyword(); }

        bool IsPowerArmorPiece(RE::TESForm* f)
        {
            auto* armo = f ? f->As<RE::TESObjectARMO>() : nullptr;
            auto* kw = ArmorKeyword();
            return armo && kw && static_cast<RE::BGSKeywordForm*>(armo)->HasKeyword(kw);
        }

        struct FrameRefs {
            RE::NiPointer<RE::TESObjectREFR> occupied, current;
        };

        FrameRefs ReadLocalFrames(RE::PlayerCharacter* player, bool in)
        {
            auto* proc = player->currentProcess;
            auto* mh = proc ? proc->middleHigh : nullptr;
            auto occupiedHandle = proc ? proc->GetOccupiedFurniture() : RE::ObjectRefHandle{};
            auto currentHandle = mh ? mh->currentFurniture : RE::ObjectRefHandle{};
            FrameRefs refs{ occupiedHandle.get(), currentHandle.get() };
            if (!IsPowerArmorFrame(refs.occupied.get())) refs.occupied.reset();
            if (!IsPowerArmorFrame(refs.current.get())) refs.current.reset();

            // Furniture handles can clear while worn. Carry only a single source
            // observed in armor, never a prior activation, marker or numeric ID.
            auto* occupied = refs.occupied.get();
            auto* current = refs.current.get();
            if (!in || (occupied && current && occupied != current)) g_wornFrame = {};
            else if (occupied || current) g_wornFrame = occupied ? occupiedHandle : currentHandle;
            return refs;
        }

        void ObserveLocalFrame(RE::PlayerCharacter* player, bool in)
        {
            auto [occupied, current] = ReadLocalFrames(player, in);
            FrameStatus now{};
            if (occupied.get()) now.occupied = occupied->GetFormID();
            if (current.get()) now.current = current->GetFormID();
            now.in = in;
            if (in || now.occupied || now.current) now.interaction = static_cast<uint32_t>(player->interactingState);
            if (now == g_localFrame) return;
            REX::INFO("[Activity] local power armor in={} occupied={:08X} current={:08X} interacting={}",
                now.in, now.occupied, now.current, now.interaction);
            g_localFrame = now;
        }
    }

    bool UsingLocalFrame()
    {
        return !g_localFrame.in && (g_localFrame.occupied || g_localFrame.current);
    }

    bool LocalPlayerUsingFrame(RE::TESObjectREFR* ref)
    {
        if (!IsPowerArmorFrame(ref)) return false;
        auto* player = RE::PlayerCharacter::GetSingleton();
        if (!player) return false;
        // The inbox runs before Activity::Tick. Recheck both live handles even
        // when the armor flag hasn't flipped yet or has just cleared on exit.
        auto [occupied, current] = ReadLocalFrames(player, RE::PowerArmor::ActorInPowerArmor(*player));
        return occupied.get() == ref || current.get() == ref || g_wornFrame.get().get() == ref;
    }

    bool IsPowerArmorFrame(RE::TESObjectREFR* ref)
    {
        constexpr uint32_t kFurnitureTypePowerArmor = 0x0003430B;  // Fallout4.esm
        auto* base = ref ? ref->GetObjectReference() : nullptr;
        auto* furn = base ? base->As<RE::TESFurniture>() : nullptr;
        return furn && furn->HasKeywordID(kFurnitureTypePowerArmor);
    }

    void NoteFrameActivation(RE::TESObjectREFR* target)
    {
        if (IsPowerArmorFrame(target))
            REX::INFO("[Activity] local power armor activation ref={:08X} base={:08X}",
                target->GetFormID(), target->GetObjectReference()->GetFormID());
    }

    // ================= seats =================

    RE::TESObjectREFR* SeatOf(RE::Actor* a_actor, uint32_t* a_marker)
    {
        auto* proc = a_actor ? a_actor->currentProcess : nullptr;
        if (!proc) return nullptr;
        auto ref = proc->GetOccupiedFurniture().get();
        if (a_marker) *a_marker = proc->middleHigh ? proc->middleHigh->occupiedFurnitureMarkerID : 0;
        return ref.get();
    }

    bool Seat(RE::Actor* a_actor, RE::TESObjectREFR* a_furniture, uint32_t a_marker)
    {
        // Never treat an armor frame as an ordinary chair, even for an older peer.
        if (!a_actor || !a_furniture || IsPowerArmorFrame(a_furniture)) return false;
        auto* cur = SeatOf(a_actor);
        if (IsPowerArmorFrame(cur) || RE::PowerArmor::ActorInPowerArmor(*a_actor)) return false;
        if (cur == a_furniture) return true;
        if (cur) a_actor->StopInteractingQuick(false, false, true);   // on another one: off it first
        return a_actor->PutActorInChairBedQuick(a_furniture, a_marker);
    }

    void Unseat(RE::Actor* a_actor)
    {
        auto* seat = SeatOf(a_actor);
        if (seat && !IsPowerArmorFrame(seat) && !RE::PowerArmor::ActorInPowerArmor(*a_actor))
            a_actor->StopInteractingQuick(false, true, true);
    }

    bool PlayIdle(RE::Actor* a_actor, RE::TESIdleForm* a_idle)
    {
        auto* proc = a_actor ? a_actor->currentProcess : nullptr;
        if (!proc || !a_idle) return false;
        // A mirrored NPC drops the idles its own AI starts; this one is its owner's.
        GraphOverride::AllowIdles(a_actor->GetFormID(), 2000);
        GraphOverride::BeginOurs();
        // Conditions not tested: they were met in the game that runs it (an idle marker's, a package's...).
        const bool ok = proc->SetupSpecialIdle(*a_actor, RE::DEFAULT_OBJECT::kActionIdle, a_idle, false, nullptr);
        GraphOverride::EndOurs();
        return ok;
    }

    void Describe(RE::Actor* a)
    {
        if (!a) { REX::INFO("[Activity] no such actor"); return; }
        uint32_t marker = 0;
        auto* seat = SeatOf(a, &marker);
        auto* mh = a->currentProcess ? a->currentProcess->middleHigh : nullptr;
        auto cur = mh ? mh->currentFurniture.get() : RE::NiPointer<RE::TESObjectREFR>{};
        REX::INFO("[Activity] {:#x}: seat {:#x} marker {} (current {:#x} marker {}) idle {:#x} last idle {:#x} furniture idle {:#x} "
                  "anim played {} | power armor {} | pos {:.0f} {:.0f} {:.0f}",
            a->GetFormID(), seat ? seat->GetFormID() : 0u, marker, cur ? cur->GetFormID() : 0u, mh ? mh->currentFurnitureMarkerID : 0u,
            mh && mh->currentIdle ? mh->currentIdle->GetFormID() : 0u, mh && mh->lastIdlePlayed ? mh->lastIdlePlayed->GetFormID() : 0u,
            mh && mh->furnitureIdle ? mh->furnitureIdle->GetFormID() : 0u, mh && mh->furnitureAnimationPlayed,
            RE::PowerArmor::ActorInPowerArmor(*a), a->GetPosition().x, a->GetPosition().y, a->GetPosition().z);
    }

    // ================= NPCs: the owner sends =================

    static void SendNpcActivity()
    {
        auto* lists = RE::ProcessLists::GetSingleton();
        auto* pl = RE::PlayerCharacter::GetSingleton();
        if (!lists || !pl) return;
        const auto now = Clock::now();
        auto visit = [&](RE::BSTArray<RE::ActorHandle>& handles) {
            for (auto& h : handles) {
                auto np = h.get();
                RE::Actor* a = np.get();
                if (!a || a == pl || !Usable(a)) continue;
                const uint32_t fid = a->GetFormID();
                if (GetPlayerIdForBody(fid) || !Authority::IOwn(a)) continue;
                if (fid >= kRuntimeIdStart && DynamicActors::IsMirrorCopy(fid)) continue;
                Sent s{};
                uint32_t marker = 0;
                auto* furn = SeatOf(a, &marker);
                if (IsPowerArmorFrame(furn)) continue;
                if (furn && Workshop::SeatKey(furn, s.seatOwner, s.seatRef)) s.marker = marker;
                // Idles outside furniture (a seat plays its own). Runtime idles don't exist elsewhere.
                // The last one its game started counts until it walks off from where it started it, or for 30 s.
                auto& last = g_sent[fid];
                if (!s.seatRef) {
                    Played p;
                    {
                        std::lock_guard l(g_playedLock);
                        if (auto it = g_played.find(fid); it != g_played.end()) p = it->second;
                    }
                    if (p.idle && now - p.at < std::chrono::seconds(30)) {
                        const auto pos = a->GetPosition();
                        const bool started = p.seq != last.idleSeq;
                        s.idleSeq = p.seq;
                        s.idlePos = started ? pos : last.idlePos;
                        const bool ended = !started && (!last.idle || pos.GetSquaredDistance(last.idlePos) > 60.0f * 60.0f);
                        if (!ended) s.idle = p.idle;
                    }
                }
                const bool same = last.seatOwner == s.seatOwner && last.seatRef == s.seatRef && last.marker == s.marker && last.idle == s.idle &&
                                  last.idleSeq == s.idleSeq;
                const bool busy = s.seatRef || s.idle;
                // On change; again every 3 s while busy (someone arriving later sees it too).
                if (same && (!busy || now - last.at < std::chrono::seconds(3))) continue;
                CoopNpcActivityMsg msg{};
                msg.npcFormId = fid;
                msg.seatOwnerId = s.seatOwner;
                msg.seatRefFormId = s.seatRef;
                msg.marker = s.marker;
                msg.idleFormId = s.idle;
                msg.idleSeq = s.idleSeq;
                Send(MessageType::CoopNpcActivity, msg);
                static int s_logged = 0;
                if (!same && s_logged++ < 80)
                    REX::INFO("[Activity] our NPC {:#x}: seat {:#x} marker {} idle {:#x} sent", fid, s.seatRef, s.marker, s.idle);
                s.at = now;
                last = s;
            }
        };
        visit(lists->highActorHandles);
        visit(lists->middleHighActorHandles);
        if (g_sent.size() > 1024) g_sent.clear();
    }

    void OnNpcActivity(const CoopNpcActivityMsg& m)
    {
        if (m.senderId == Authority::MyId()) return;
        RE::Actor* npc = DynamicActors::ResolveNpc(m.senderId, m.npcFormId);
        if (!npc || Authority::IOwn(npc)) return;
        auto& w = g_want[npc->GetFormID()];
        const uint32_t seat = m.seatRefFormId ? Workshop::LocalSeat(m.seatOwnerId, m.seatRefFormId) : 0;
        if (seat != w.seat || m.marker != w.marker) { w.tries = 0; w.nextTry = {}; }
        static int s_logged = 0;
        if ((seat != w.seat || m.idleFormId != w.idle) && s_logged++ < 80)
            REX::INFO("[Activity] player {}'s NPC {:#x}: seat {:#x} (here {:#x}) marker {} idle {:#x}", m.senderId, npc->GetFormID(),
                m.seatRefFormId, seat, m.marker, m.idleFormId);
        w.owner = m.senderId;
        w.seat = seat;
        w.marker = m.marker;
        w.idle = m.idleFormId;
        w.idleSeq = m.idleSeq;
        w.at = Clock::now();
    }

    // ================= NPCs: the copies do it =================

    static void ApplyNpcActivity()
    {
        const auto now = Clock::now();
        for (auto it = g_want.begin(); it != g_want.end();) {
            const uint32_t local = it->first;
            Want& w = it->second;
            auto* a = Lookup<RE::Actor>(local);
            // Ours now (the area moved to us), or gone: its own AI decides again.
            if (!a || Authority::IOwn(a) || a->IsDead(false)) { it = g_want.erase(it); continue; }
            if (!a->Get3D()) { w.seated = 0; ++it; continue; }
            // The owner stopped telling us (it went out of its range): nothing to show.
            const bool stale = now - w.at > std::chrono::seconds(12);
            const uint32_t wantSeat = stale ? 0 : w.seat;
            auto* cur = SeatOf(a);
            if (IsPowerArmorFrame(cur)) { it = g_want.erase(it); continue; }
            if (wantSeat) {
                auto* furn = Lookup<RE::TESObjectREFR>(wantSeat);
                if (IsPowerArmorFrame(furn)) { it = g_want.erase(it); continue; }
                if (furn && cur == furn) {
                    if (!w.seated) REX::INFO("[Activity] NPC {:#x} is on {:#x} like its owner's copy", local, wantSeat);
                    w.seated = wantSeat;
                    // tries are NOT reset here: a copy that sits and then gets up again by itself was put back
                    // every 1.5 s for good. 6 sits per seat its owner picks.
                } else if (furn && furn->Get3D() && w.tries < 6 && now >= w.nextTry) {
                    // A seat someone else holds here (our own NPC on that chair) can't be taken: tried a few times.
                    const bool ok = Seat(a, furn, w.marker);
                    ++w.tries;
                    w.nextTry = now + std::chrono::milliseconds(1500);
                    if (ok) w.seated = wantSeat;
                    REX::INFO("[Activity] NPC {:#x}: onto {:#x} marker {} -> {} (try {})", local, wantSeat, w.marker, ok, w.tries);
                } else if (w.seated && cur != furn) {
                    w.seated = 0;   // got off again behind our back: retried
                }
            } else if (w.seated || (cur && w.at != Clock::time_point{})) {
                // Its owner's copy got up. A copy that sits straight back down (its own AI picked the chair)
                // is only asked a few times: every frame meant 900+ unseats in a row.
                if (w.seated) { w.tries = 0; w.nextTry = {}; }
                w.seated = 0;
                if (cur && w.tries < 6 && now >= w.nextTry) {
                    Unseat(a);
                    ++w.tries;
                    w.nextTry = now + std::chrono::milliseconds(1500);
                    REX::INFO("[Activity] NPC {:#x}: off its seat like its owner's copy (try {})", local, w.tries);
                }
            }
            // Idles outside furniture, as its owner's copy plays them.
            // The same idle started again over there (a smoker's next drag) is played again here.
            const uint32_t wantIdle = (stale || w.seated) ? 0 : w.idle;
            if (wantIdle != w.idlePlayed || (wantIdle && w.idleSeq != w.idleSeqPlayed)) {
                if (wantIdle) {
                    const bool ok = PlayIdle(a, Lookup<RE::TESIdleForm>(wantIdle));
                    static int s_logged = 0;
                    if (s_logged++ < 60) REX::INFO("[Activity] NPC {:#x}: idle {:#x} -> {}", local, wantIdle, ok);
                } else if (w.idlePlayed) {
                    GraphOverride::SendEvent(a, "IdleStop");
                }
                w.idlePlayed = wantIdle;
                w.idleSeqPlayed = w.idleSeq;
            }
            ++it;
        }
    }

    bool MirrorSeated(uint32_t a_local)
    {
        auto it = g_want.find(a_local);
        return it != g_want.end() && it->second.seated != 0;
    }

    // ================= power armor =================

    static void SendPowerArmor()
    {
        auto* pl = RE::PlayerCharacter::GetSingleton();
        if (!pl) return;
        Armor now{};
        now.in = RE::PowerArmor::PlayerInPowerArmor();
        ObserveLocalFrame(pl, now.in);
        if (now.in && pl->inventoryList) {
            for (auto& item : pl->inventoryList->data) {
                if (!item.object || !IsPowerArmorPiece(item.object) || item.object->GetFormID() >= kRuntimeIdStart) continue;
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get())
                    if (s->IsEquipped()) { now.pieces.push_back(item.object->GetFormID()); break; }
            }
            std::sort(now.pieces.begin(), now.pieces.end());
        }
        const auto t = Clock::now();
        const bool same = now.in == g_myArmor.in && now.pieces == g_myArmor.pieces;
        if (same && (!now.in || t - g_myArmorSent < std::chrono::seconds(5))) return;
        if (!same) REX::INFO("[Activity] we're {} power armor ({} pieces): sent", now.in ? "in" : "out of", now.pieces.size());
        g_myArmor = now;
        g_myArmorSent = t;
        CoopPowerArmorMsg msg{};
        msg.inArmor = now.in ? 1 : 0;
        msg.count = static_cast<uint8_t>(std::min<size_t>(now.pieces.size(), std::size(msg.pieces)));
        std::copy_n(now.pieces.begin(), msg.count, msg.pieces);
        Send(MessageType::CoopPowerArmor, msg);
    }

    void OnPowerArmor(const CoopPowerArmorMsg& m)
    {
        if (m.senderId == Authority::MyId()) return;
        // Keep protocol 17 intact. A peer in armor is still represented by its
        // ordinary body. Rendering or dropping a usable frame here risks taking
        // over a local interaction and duplicating or deleting the player's gear.
        if (!m.inArmor) {
            if (g_reportedArmor.erase(m.senderId))
                REX::INFO("[Activity] player {} is out of power armor (status only)", m.senderId);
            return;
        }
        std::vector<uint32_t> pieces(m.pieces, m.pieces + std::min<size_t>(m.count, std::size(m.pieces)));
        std::erase(pieces, 0u);
        auto& last = g_reportedArmor[m.senderId];
        if (last.in && last.pieces == pieces) return;
        last = { true, std::move(pieces) };
        REX::INFO("[Activity] player {} is in power armor ({} pieces, status only, no local frame)",
            m.senderId, last.pieces.size());
    }

    // ================= tick =================

    void Tick()
    {
        static uint32_t s_tick = 0;
        ++s_tick;
        auto& settings = Coop::GetSettings();
        if (settings.combatAnims) {
            if (s_tick % 3 == 0) SendNpcActivity();   // ~3/s
            ApplyNpcActivity();
        }
        if (settings.equipment) SendPowerArmor();
        else if (settings.items) {
            if (auto* player = RE::PlayerCharacter::GetSingleton())
                ReadLocalFrames(player, RE::PowerArmor::ActorInPowerArmor(*player));
        } else g_wornFrame = {};
    }

    void InstallHooks() { InstallIdleHook(); }

    void Reset()
    {
        g_sent.clear();
        g_want.clear();
        g_myArmor = {};
        g_myArmorSent = {};
        g_reportedArmor.clear();
        g_localFrame = {};
        g_wornFrame = {};
    }

    void OnGameLoaded()
    {
        // A load need not disconnect first. Never touch references inherited
        // from an earlier build or resolve handles from the previous world.
        Reset();
        std::lock_guard l(g_playedLock);
        g_played.clear();
    }
}
