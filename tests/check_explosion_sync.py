"""Exercise the real explosion synchronizer with delayed marker movement and a fake clock."""
from msvc_check import root, run_check

src = root / "client-ng/src"
network = (src / "network/NetworkClient.h").read_text(encoding="utf-8")
packet = network[network.index("struct CoopExplosionMsg {"):network.index("struct CoopWorldReqMsg {")]
header = (src / "sync/Explosions.h").read_text(encoding="utf-8")
code = (src / "sync/Explosions.cpp").read_text(encoding="utf-8")
code = "\n".join(line for line in code.splitlines() if not line.startswith('#include "'))
# A queued event has to retain its original receipt time through dispatch.
coop = (src / "sync/CoopSync.cpp").read_text(encoding="utf-8")
assert "Explosions::OnReceived(*m, item.receivedAt)" in coop
for entry in ("void Tick()", "void OnGameLoaded()", "void OnDisconnected()"):
    begin = coop.index(entry)
    assert "Explosions::Reset();" in coop[begin:coop.index("\n    }", begin)], entry

clock = "using Clock = std::chrono::steady_clock;"
assert code.count(clock) == 1
code = code.replace(clock, "using Clock = FakeClock;")

cpp = r"""
#define _CRT_SECURE_NO_WARNINGS
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <memory>
#include <vector>
using namespace std::chrono_literals;
#undef assert
#define assert(x) do { if (!(x)) { std::fprintf(stderr, "FAILED at %d: %s\n", __LINE__, #x); std::exit(1); } } while (false)

struct FakeClock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{10s};
    static time_point now() { return t; }
};
namespace Network {
""" + packet + r"""
    enum class MessageType { CoopExplosion };
    struct NetworkClient {
        uint64_t session = 1;
        std::vector<CoopExplosionMsg> sent;
        static NetworkClient& GetInstance() { static NetworkClient n; return n; }
        uint64_t ActiveSession() const { return session; }
        uint32_t GetPlayerId() const { return 1; }
        void SendPacket(MessageType, const void* data, uint32_t size) {
            assert(session && size == sizeof(CoopExplosionMsg));
            sent.push_back(*static_cast<const CoopExplosionMsg*>(data));
        }
    };
}
auto& net = Network::NetworkClient::GetInstance();
namespace REX { void INFO(auto&&...) {} void WARN(auto&&...) {} }
""" + header[header.index("namespace RE {"):] + r"""
constexpr uint32_t space = 42, effect = 123, markerId = 0xff000001;
bool loading = false, markerReady = true;
uint32_t current = space;
namespace RE {
    struct NiPoint3 { float x = 0, y = 0, z = 0; };
    struct TESForm {
        uint32_t id;
        explicit TESForm(uint32_t n) : id(n) {}
        virtual ~TESForm() = default;
        uint32_t GetFormID() const { return id; }
        template<class T> T* As() { return dynamic_cast<T*>(this); }
        static TESForm* GetFormByID(uint32_t);
    };
    struct BGSExplosion : TESForm { using TESForm::TESForm; };
    BGSExplosion fx(effect);
    TESForm markerBase(0x3B);
    TESForm* TESForm::GetFormByID(uint32_t n) {
        if (n == effect) return &fx;
        if (n == markerBase.id) return &markerBase;
        return nullptr;
    }
    struct ObjectRefHandle {
        TESObjectREFR* ptr;
        std::weak_ptr<int> life;
        struct Ref { TESObjectREFR* ptr; TESObjectREFR* get() const { return ptr; } };
        Ref get() const { return {life.expired() ? nullptr : ptr}; }
        explicit operator bool() const { return !life.expired(); }
    };
    class TESObjectREFR : public TESForm {
    public:
        TESForm* base;
        NiPoint3 pos;
        uint32_t world = space;
        bool deleted = false, disabled = false;
        std::shared_ptr<int> life = std::make_shared<int>(0);
        TESObjectREFR(uint32_t n, TESForm* b, NiPoint3 pt) : TESForm(n), base(b), pos(pt) {}
        TESForm* GetObjectReference() { return base; }
        ObjectRefHandle GetHandle() { return {this, life}; }
        NiPoint3 GetPosition() const { return pos; }
        bool IsDeleted() const { return deleted; }
        bool IsDisabled() const { return disabled; }
    };
    struct PlayerCharacter {
        NiPoint3 pos;
        NiPoint3 GetPosition() const { return pos; }
        static PlayerCharacter* GetSingleton() { static PlayerCharacter p; return &p; }
    };
    std::vector<TESObjectREFR> markers = [] {
        std::vector<TESObjectREFR> result;
        for (unsigned i = 0; i < F4MP::Explosions::kReplaySlots; ++i)
            result.emplace_back(markerId + i, &markerBase, NiPoint3{});
        return result;
    }();
    auto& marker = markers.front();
    std::deque<TESObjectREFR> refs;
    TESObjectREFR& add(NiPoint3 pos) {
        return refs.emplace_back(markerId + F4MP::Explosions::kReplaySlots + uint32_t(refs.size()), &fx, pos);
    }
    namespace BSContainer { enum class ForEachResult { kContinue, kStop }; }
    struct TES {
        static TES* GetSingleton() { static TES world; return &world; }
        void ForEachReferenceInRange(NiPoint3 at, float radius, auto visit) {
            for (auto& ref : refs) {
                if (std::hypot(at.x-ref.pos.x, at.y-ref.pos.y, at.z-ref.pos.z) <= radius &&
                    visit(&ref) == BSContainer::ForEachResult::kStop) break;
            }
        }
    };

    // Console requests and the marker's observed coordinates are deliberately independent.
    namespace Console {
        unsigned moves = 0, axes = 0;
        NiPoint3 goals[F4MP::Explosions::kReplaySlots]{};
        auto& wanted = goals[0];
        std::vector<NiPoint3> played;
        void ExecuteCommand(const char* cmd) {
            unsigned id = 0, form = 0;
            char axis = 0;
            float value = 0;
            assert(std::sscanf(cmd, "%x.", &id) == 1 && id >= markerId && id - markerId < markers.size());
            auto& target = markers[id - markerId];
            auto& goal = goals[id - markerId];
            if (std::sscanf(cmd, "%x.setpos %c %f", &id, &axis, &value) == 3) {
                assert(axis >= 'x' && axis <= 'z');
                (axis == 'x' ? goal.x : axis == 'y' ? goal.y : goal.z) = value;
                ++axes;
            } else if (std::sscanf(cmd, "%x.placeatme %x", &id, &form) == 2) {
                assert(form == effect && current == target.world && !loading && net.session);
                played.push_back(target.pos);
                add(target.pos);
            } else {
                int end = 0;
                std::sscanf(cmd, "%x.moveto player%n", &id, &end);
                assert(end && !cmd[end]);
                ++moves;
            }
        }
    }
}
namespace F4MP::Authority {
    uint32_t LocalSpace() { return current; }
    uint32_t SpaceOf(RE::TESObjectREFR* r) { return r->world; }
}
namespace F4MP::Explosions {
    bool Transitioning() { return loading; }
    RE::TESObjectREFR* ReplayMarker(unsigned slot) { return markerReady ? &RE::markers.at(slot) : nullptr; }
}
""" + code + r"""

using namespace F4MP::Explosions;
using namespace RE::Console;
auto& marker = RE::marker;
auto& player = *RE::PlayerCharacter::GetSingleton();
constexpr Network::CoopExplosionMsg first{2, effect, 500, 25, -75, space};
constexpr Network::CoopExplosionMsg other{3, effect, 2500, -80, 90, space};
void advance(int ticks = 1) {
    while (ticks-- > 0) { FakeClock::t += 100ms; Tick(); }
}
void receive(Network::CoopExplosionMsg m = first, std::chrono::milliseconds age = 0ms) {
    OnReceived(m, FakeClock::now() - age);
}
void start() {
    Reset();
    RE::refs.clear();
    net.sent.clear();
    net.session = 1;
    for (unsigned i = 0; i < kReplaySlots; ++i) {
        RE::markers[i] = RE::TESObjectREFR(markerId + i, &RE::markerBase, {});
        goals[i] = {};
    }
    player.pos = {};
    moves = axes = 0;
    played.clear();
    current = space;
    markerReady = true;
    loading = false;
    Tick();
    advance(40);
}
int main() {
    // Both ends of a load: expired inbox entries and fresh arrivals before settling.
    start();
    receive(first, 751ms);
    receive(first, -1ms);
    advance(2);
    assert(!axes && played.empty());
    receive();
    FakeClock::t += 6500ms;
    receive(other);
    RE::add({2000, 0, 0});
    Tick();
    advance(28);
    receive();
    advance(5);
    assert(!axes && played.empty() && net.sent.empty());
    receive();
    advance();
    assert(axes == 3 && played.empty());
    marker.pos = wanted;
    loading = true;
    advance(2);
    loading = false;
    advance(32);
    assert(played.empty());

    // Unknown / wrong space, unrelated form, self, zero sender and out-of-scan range.
    start();
    auto bad = first; bad.space = 0; receive(bad);
    bad.space = space + 1; receive(bad);
    bad = first; bad.senderId = 1; receive(bad);
    bad.senderId = 0; receive(bad);
    bad = first; bad.explosionFormId = RE::markerBase.id; receive(bad);
    bad.explosionFormId = 456; receive(bad);
    bad = first; bad.x = 7000; receive(bad);
    advance(3);
    assert(!axes && played.empty());
    current = 0;
    receive();
    advance(2);
    current = space;
    advance(32);
    assert(!axes && played.empty());

    // Invalidate at the point between position and use, even if IDs would match again.
    for (int cause = 0; cause < 5; ++cause) {
        start();
        receive();
        advance();
        assert(axes == 3);
        marker.pos = wanted;
        if (cause == 0) net.session = 0;
        if (cause == 1) net.session = 2;
        if (cause == 2) current = space + 1;
        if (cause == 3) Reset();
        if (cause == 4) player.pos = {9000, 0, 0};
        advance(2);
        net.session = 1; current = space; player.pos = {};
        advance(33);
        assert(played.empty());
    }

    // Marker stayed at the player / old point until the deadline. No late fallback.
    start();
    receive();
    advance(7);
    assert(axes == 3 && played.empty());
    marker.pos = wanted;
    advance(2);
    assert(played.empty());
    receive();
    markerReady = false;
    advance(8);
    markerReady = true;
    advance(2);
    assert(axes == 3 && played.empty());

    // Only a live, dedicated marker in the right space can be positioned.
    start();
    marker.disabled = true;
    receive();
    advance();
    marker.disabled = false; marker.deleted = true;
    advance();
    marker.deleted = false; marker.base = &RE::fx;
    advance();
    assert(!axes && !moves && played.empty());
    marker.base = &RE::markerBase; marker.world = 7;
    advance();
    assert(!axes && moves == 1 && played.empty());
    marker.world = space;
    advance();
    assert(axes == 3 && played.empty());
    marker.pos = wanted;
    advance();
    assert(played.size() == 1 && net.sent.empty());

    // Two events in one drain. Verify all coordinates and let the engine lag one frame.
    start();
    receive();
    receive();
    receive(other);
    advance();
    assert(axes == 6 && played.empty());
    marker.pos = wanted; marker.pos.z += 15;
    RE::markers[1].pos = goals[1];
    advance();
    assert(played.size() == 1 && axes == 6);
    assert(played[0].x == other.x && played[0].y == other.y && played[0].z == other.z);
    marker.pos = wanted;
    advance();
    assert(played.size() == 2 && axes == 6);
    assert(played[1].x == first.x && played[1].y == first.y && played[1].z == first.z);
    auto echo = first; echo.x += 1; echo.senderId = 4;
    receive(echo);
    advance(320);
    assert(played.size() == 2 && axes == 6 && net.sent.empty());

    // A full queue can drain within the original deadline, even with one stuck marker.
    for (int stuck : {0, 1}) {
        start();
        for (int i = 0; i < 8; ++i) {
            auto burst = first;
            burst.x += 500 * i;
            receive(burst);
        }
        for (int cycle = 0; cycle < 9; ++cycle) {
            advance();
            for (unsigned i = stuck; i < kReplaySlots; ++i) RE::markers[i].pos = goals[i];
        }
        assert(axes == 24 && played.size() == 8 - stuck && net.sent.empty());
        for (int i = stuck; i < 8; ++i) {
            const auto& point = played[i - stuck];
            assert(point.x == first.x + 500 * i && point.y == first.y && point.z == first.z);
        }
    }

    // A small placement offset can put the live replay just outside the send radius.
    // Walking closer after the echo window expires must not turn it into a new event.
    start();
    auto edge = first;
    edge.x = 5999; edge.y = edge.z = 0;
    receive(edge);
    advance();
    marker.pos = wanted;
    marker.pos.x += 2;
    advance(28);
    assert(played.size() == 1 && net.sent.empty());
    player.pos.x = 8;
    advance(2);
    assert(net.sent.empty());

    // References still alive after 30 s must not be re-announced. A recycled address is new.
    start();
    auto& local = RE::add({first.x, first.y, first.z});
    advance();
    assert(net.sent.size() == 1 && net.sent[0].space == space && net.sent[0].explosionFormId == effect);
    receive(echo);
    advance(320);
    assert(net.sent.size() == 1 && !axes && played.empty());
    local.life = std::make_shared<int>(1);
    advance();
    assert(net.sent.size() == 2);
    RE::add({other.x, other.y, other.z});
    advance();
    assert(net.sent.size() == 3);
    std::puts("Explosion sync checks passed");
}
"""
run_check(cpp, "explosion-sync-")
