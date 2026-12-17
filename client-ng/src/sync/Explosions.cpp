// FathersFallout - online co-op for Fallout 4
// Copyright (C) 2026 FatherLamb. Licensed under the GNU GPL v3 with additional terms: see LICENSE
// and NOTICE ("FathersFallout" and "FatherLamb" are reserved names; modified versions must be renamed).

#include "pch.h"
#include "sync/Explosions.h"
#include "sync/Authority.h"
#include "network/NetworkClient.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <deque>
#include <unordered_map>

namespace F4MP::Explosions
{
    using namespace Network;
    using Clock = std::chrono::steady_clock;

    namespace
    {
        constexpr float kScanRadius = 6000.0f;
        constexpr auto kMaxAge = std::chrono::milliseconds(750);
        constexpr auto kSettle = std::chrono::seconds(3);
        constexpr auto kEchoWindow = std::chrono::milliseconds(2500);

        struct Recent {
            uint32_t form;
            RE::NiPoint3 pos;
            Clock::time_point at;
        };
        struct Pending {
            CoopExplosionMsg msg;
            Clock::time_point received;
            uint32_t marker = 0;  // nonzero only after a positioning pass
            unsigned slot = kReplaySlots;
        };

        // A live reference is still the SAME event after 30 seconds. Weak handles
        // distinguish object reuse without keeping anything alive or dereferencing old addresses.
        std::unordered_map<RE::TESObjectREFR*, RE::ObjectRefHandle> g_seen;
        std::deque<Recent> g_replays, g_sent;
        std::deque<Pending> g_pending;
        uint64_t g_session = 0;
        uint32_t g_space = 0;
        Clock::time_point g_lastTick{}, g_acceptSince{}, g_lastSweep{};

        float Dist(const RE::NiPoint3& a, const RE::NiPoint3& b)
        {
            const float dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
            return std::sqrt(dx * dx + dy * dy + dz * dz);
        }

        RE::NiPoint3 Point(const CoopExplosionMsg& m) { return { m.x, m.y, m.z }; }

        bool Near(std::deque<Recent>& list, const RE::NiPoint3& pos, Clock::time_point now,
                  std::chrono::milliseconds window, float radius, uint32_t form = 0)
        {
            while (!list.empty() && now - list.front().at > kEchoWindow) list.pop_front();
            for (const auto& r : list)
                if ((!form || form == r.form) && now - r.at <= window && Dist(r.pos, pos) <= radius) return true;
            return false;
        }

        void Drop(const CoopExplosionMsg& m, const char* reason, Clock::time_point received)
        {
            static unsigned count = 0;
            if (++count <= 30 || count % 100 == 0)
                REX::INFO("[Explosions] dropped {} from player {} form {:08X} age {} ms", reason,
                    m.senderId, m.explosionFormId, std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - received).count());
        }

        // Never execute setpos and placeatme in the same pass. The engine can still
        // use the previous marker location until the next frame, even across cells.
        void AdvanceReplay(const RE::NiPoint3& here, Clock::time_point now)
        {
            // Each event keeps its own marker through position verification. Even after
            // firing, leave it in place for the remainder of this tick.
            std::array<bool, kReplaySlots> busy{};
            for (const auto& p : g_pending)
                if (p.slot < kReplaySlots) busy[p.slot] = true;
            for (auto it = g_pending.begin(); it != g_pending.end();) {
                auto& p = *it;
                const auto& m = p.msg;
                const auto pos = Point(m);
                const char* reason = nullptr;
                if (p.received < g_acceptSince || p.received > now || now - p.received > kMaxAge)
                    reason = "stale";
                else if (m.space != g_space || !(Dist(here, pos) <= kScanRadius))
                    reason = "out of range";
                else if (Near(g_sent, pos, now, kEchoWindow, 16.f, m.explosionFormId) ||
                         Near(g_replays, pos, now, kEchoWindow, 16.f, m.explosionFormId))
                    reason = "duplicate";
                if (reason) {
                    Drop(m, reason, p.received);
                    it = g_pending.erase(it);
                    continue;
                }
                auto* form = RE::TESForm::GetFormByID(m.explosionFormId);
                if (!form || !form->As<RE::BGSExplosion>()) {
                    it = g_pending.erase(it);
                    continue;
                }
                if (p.slot == kReplaySlots) {
                    auto free = std::find(busy.begin(), busy.end(), false);
                    if (free == busy.end()) { ++it; continue; }
                    p.slot = static_cast<unsigned>(free - busy.begin());
                    *free = true;
                }
                auto* marker = ReplayMarker(p.slot);
                if (!marker || marker->IsDisabled() || marker->IsDeleted()) { ++it; continue; }
                auto* base = marker->GetObjectReference();
                const auto id = marker->GetFormID();
                if (!base || base->GetFormID() != 0x3B || id < 0xFF000000u) { ++it; continue; }
                char cmd[96];
                if (Authority::SpaceOf(marker) != g_space) {
                    p.marker = 0;
                    std::snprintf(cmd, sizeof(cmd), "%X.moveto player", id);
                    RE::Console::ExecuteCommand(cmd);
                    ++it;
                    continue;
                }
                if (p.marker != id) {
                    auto move = [&](char axis, float v) {
                        std::snprintf(cmd, sizeof(cmd), "%X.setpos %c %.2f", id, axis, v);
                        RE::Console::ExecuteCommand(cmd);
                    };
                    move('x', pos.x);
                    move('y', pos.y);
                    move('z', pos.z);
                    p.marker = id;
                    ++it;
                    continue;
                }
                const auto actual = marker->GetPosition();
                if (!(Dist(actual, pos) <= 4.f)) { ++it; continue; }  // no fallback to the player
                if (NetworkClient::GetInstance().ActiveSession() != g_session || Transitioning() ||
                    Authority::LocalSpace() != m.space || Clock::now() - p.received > kMaxAge) return;

                std::snprintf(cmd, sizeof(cmd), "%X.placeatme %X 1", id, m.explosionFormId);
                g_replays.push_back({ m.explosionFormId, actual, now });
                RE::Console::ExecuteCommand(cmd);
                REX::INFO("[Explosions] player {} form {:08X} replayed at {:.0f} {:.0f} {:.0f} wanted {:.0f} {:.0f} {:.0f} age {} ms",
                    m.senderId, m.explosionFormId, actual.x, actual.y, actual.z, pos.x, pos.y, pos.z,
                    std::chrono::duration_cast<std::chrono::milliseconds>(now - p.received).count());
                it = g_pending.erase(it);
            }
        }
    }

    void Tick()
    {
        auto& net = NetworkClient::GetInstance();
        const auto session = net.ActiveSession();
        auto* pl = RE::PlayerCharacter::GetSingleton();
        auto* tes = RE::TES::GetSingleton();
        const auto space = Authority::LocalSpace();
        if (!session || !pl || !tes || !space) { Reset(); return; }
        const auto now = Clock::now();
        const bool gap = now - g_lastTick >= std::chrono::seconds(1);
        g_lastTick = now;
        const bool transition = Transitioning();
        if (session != g_session || space != g_space || gap || transition) {
            for (const auto& p : g_pending) Drop(p.msg, "transition", p.received);
            g_pending.clear();
            g_session = session;
            g_space = space;
            g_acceptSince = now + kSettle;
            if (transition) return;  // do not enumerate a cell while it is being unloaded
        }
        if (now - g_lastSweep >= std::chrono::seconds(1)) {
            std::erase_if(g_seen, [](const auto& entry) { return entry.second.get().get() != entry.first; });
            g_lastSweep = now;
        }
        const auto here = pl->GetPosition();
        if (now >= g_acceptSince) AdvanceReplay(here, now);

        // Prime during the quiet period too. Anything already present on arrival
        // must never be published as a new local explosion when the period ends.
        tes->ForEachReferenceInRange(here, kScanRadius + 256.f, [&](RE::TESObjectREFR* ref) {
            auto* base = ref ? ref->GetObjectReference() : nullptr;
            if (!base || !base->As<RE::BGSExplosion>() || ref->IsDeleted() || ref->IsDisabled())
                return RE::BSContainer::ForEachResult::kContinue;
            const auto it = g_seen.find(ref);
            if (it != g_seen.end() && it->second.get().get() == ref)
                return RE::BSContainer::ForEachResult::kContinue;
            const auto handle = ref->GetHandle();
            if (!handle) return RE::BSContainer::ForEachResult::kContinue;
            g_seen.insert_or_assign(ref, handle);
            if (now < g_acceptSince || Authority::SpaceOf(ref) != space)
                return RE::BSContainer::ForEachResult::kContinue;
            const auto pos = ref->GetPosition();
            if (!(Dist(here, pos) <= kScanRadius) ||
                Near(g_replays, pos, now, kEchoWindow, 1200.f) ||
                Near(g_sent, pos, now, std::chrono::milliseconds(400), 300.f) ||
                net.ActiveSession() != session) return RE::BSContainer::ForEachResult::kContinue;
            CoopExplosionMsg msg{};
            msg.explosionFormId = base->GetFormID();
            msg.x = pos.x; msg.y = pos.y; msg.z = pos.z;
            msg.space = space;
            net.SendPacket(MessageType::CoopExplosion, &msg, sizeof(msg));
            g_sent.push_back({ msg.explosionFormId, pos, now });
            REX::INFO("[Explosions] explosion {:08X} at {:.0f} {:.0f} {:.0f}: sent", msg.explosionFormId, pos.x, pos.y, pos.z);
            return RE::BSContainer::ForEachResult::kContinue;
        });
    }

    void OnReceived(const CoopExplosionMsg& m, Clock::time_point received)
    {
        auto& net = NetworkClient::GetInstance();
        const auto now = Clock::now();
        if (!m.senderId || m.senderId == net.GetPlayerId() || !g_session || net.ActiveSession() != g_session ||
            !m.space || m.space != g_space || received < g_acceptSince || received > now || now - received > kMaxAge) {
            Drop(m, "stale or wrong space", received);
            return;
        }
        for (const auto& p : g_pending)
            if (p.msg.explosionFormId == m.explosionFormId && Dist(Point(p.msg), Point(m)) <= 16.f) return;
        if (g_pending.size() < 8) g_pending.push_back({ m, received });
        else Drop(m, "queue full", received);
    }

    void Reset()
    {
        g_seen.clear();
        g_replays.clear();
        g_sent.clear();
        g_pending.clear();
        g_session = g_space = 0;
        g_lastTick = g_acceptSince = g_lastSweep = {};
    }
}
