"""Compile the real Activity armor, seat and reset code without a running game."""
from msvc_check import root, run_check

src = root / "client-ng/src"
activity = (src / "sync/Activity.cpp").read_text(encoding="utf-8")
network = (src / "network/NetworkClient.h").read_text(encoding="utf-8")


def section(first, last, source=activity):
    start = source.index(first)
    return source[start:source.index(last, start)]


# No frame creation / disposal on retry, disconnect, save or load, including old bridge helpers.
for symbol in ("PlaceAtMe", "CreateReferenceAtLocation", "EnterPowerArmor", "ExitPowerArmor",
               "PlaceLeftFrame", "SetWantsDelete", "MarkAsDeleted", "BodyInPowerArmor"):
    assert symbol not in activity, symbol

cpp = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <iterator>
#include <mutex>
#include <unordered_map>
#include <utility>
#include <vector>
""" + section("struct CoopPowerArmorMsg {", "struct CoopPlayerVitalsMsg", network) + r"""
struct Clock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{};
    static time_point now() { return t; }
};
namespace REX {
    int logs = 0;
    template<class... T> void INFO(const char*, T...) { ++logs; }
}
namespace RE {
    template<class T> struct NiPointer {
        T* value{};
        T* get() const { return value; }
        T* operator->() const { return value; }
        void reset() { value = nullptr; }
    };
    struct TESForm {
        uint32_t id;
        TESForm(uint32_t id) : id(id) {}
        virtual ~TESForm() = default;
        uint32_t GetFormID() const { return id; }
        template<class T> T* As() { return dynamic_cast<T*>(this); }
    };
    struct BGSKeyword {};
    struct BGSKeywordForm {
        bool gear;
        bool HasKeyword(BGSKeyword*) { return gear; }
    };
    struct TESObjectARMO : TESForm, BGSKeywordForm {
        TESObjectARMO(uint32_t id, bool pa = true) : TESForm(id), BGSKeywordForm{pa} {}
    };
    struct TESFurniture : TESForm {
        bool frame;
        TESFurniture(uint32_t id, bool f) : TESForm(id), frame(f) {}
        bool HasKeywordID(uint32_t id) { return id == 0x3430B && frame; }
    };
    struct TESObjectREFR : TESForm {
        TESForm* base;
        TESObjectREFR(uint32_t id, TESForm* base) : TESForm(id), base(base) {}
        TESForm* GetObjectReference() { return base; }
    };
    struct Handle {
        TESObjectREFR* ref{};
        NiPointer<TESObjectREFR> get() const { return {ref}; }
    };
    using ObjectRefHandle = Handle;
    struct Middle { Handle currentFurniture; uint32_t occupiedFurnitureMarkerID = 0; };
    struct Proc {
        Middle* middleHigh = nullptr;
        Handle occupied;
        Handle GetOccupiedFurniture() { return occupied; }
    };
    struct Actor {
        Proc* currentProcess = nullptr;
        bool in = false;
        int stops = 0, sits = 0;
        void StopInteractingQuick(bool, bool, bool) { ++stops; }
        bool PutActorInChairBedQuick(TESObjectREFR*, uint32_t) { ++sits; return true; }
    };
    struct Stack { bool worn; NiPointer<Stack> nextStack; bool IsEquipped() { return worn; } };
    struct Inventory {
        struct Item { TESForm* object; NiPointer<Stack> stackData; };
        std::vector<Item> data;
    };
    struct PlayerCharacter : Actor {
        Inventory* inventoryList = nullptr;
        uint32_t interactingState = 0;
        static inline PlayerCharacter* singleton = nullptr;
        static PlayerCharacter* GetSingleton() { return singleton; }
    };
    namespace PowerArmor {
        BGSKeyword* GetArmorKeyword() { static BGSKeyword kw; return &kw; }
        bool PlayerInPowerArmor() { return PlayerCharacter::singleton->in; }
        bool ActorInPowerArmor(Actor& actor) { return actor.in; }
    }
}
namespace Authority { uint32_t MyId() { return 51; } }
namespace Coop {
    struct Settings { bool combatAnims = false, equipment = true, items = true; };
    Settings& GetSettings() { static Settings settings; return settings; }
}
namespace Activity {
    std::vector<CoopPowerArmorMsg> sent;
    enum class MessageType { CoopPowerArmor };
    void Send(MessageType, const CoopPowerArmorMsg& m) { sent.push_back(m); }
    void SendNpcActivity() {}
    void ApplyNpcActivity() {}
    void InstallIdleHook() {}
    bool IsPowerArmorFrame(RE::TESObjectREFR*);
    RE::TESObjectREFR* SeatOf(RE::Actor*, uint32_t* = nullptr);
    namespace {
        std::mutex g_playedLock;
        std::vector<int> g_played, g_sent, g_want;
        constexpr uint32_t kRuntimeIdStart = 0xFF000000;
""" + section("struct Armor {", "    bool PlayIdle(") + activity[activity.index("    static void SendPowerArmor()"):] + r"""
int main() {
    using namespace Activity;
    Tick();  // loading, no player
    RE::PlayerCharacter player;
    RE::PlayerCharacter::singleton = &player;
    Tick();
    assert(sent.empty());

    RE::TESFurniture frameBase(0x2079E, true), seatBase(15, false);
    RE::TESObjectREFR frame(0xFF000009, &frameBase), chair(20, &seatBase), missing(21, nullptr);
    RE::TESObjectREFR other(0x370E3, &frameBase), reused(frame.id, &frameBase);
    assert(IsPowerArmorFrame(&frame) && !IsPowerArmorFrame(&missing) && !IsPowerArmorFrame(nullptr));
    NoteFrameActivation(&chair);
    assert(REX::logs == 0);
    NoteFrameActivation(&frame);
    assert(REX::logs == 1);
    assert(!LocalPlayerUsingFrame(&frame));  // activation can be a manual transfer
    RE::Middle middle{{&frame}};
    RE::Proc proc{&middle, {}};
    player.currentProcess = &proc;
    player.interactingState = 3;
    // Messages are processed before the first activity tick.
    assert(LocalPlayerUsingFrame(&frame) && !LocalPlayerUsingFrame(&other));
    assert(!LocalPlayerUsingFrame(&chair) && !LocalPlayerUsingFrame(&reused));
    proc.occupied = {&frame};
    middle.currentFurniture = {};
    assert(LocalPlayerUsingFrame(&frame));
    middle.currentFurniture = {&frame};
    Tick();
    assert(g_localFrame.current == frame.id && g_localFrame.occupied == frame.id);
    assert(UsingLocalFrame());
    assert(g_localFrame.interaction == 3 && !g_localFrame.in && sent.empty());

    RE::Actor actor;
    actor.currentProcess = &proc;
    assert(!Seat(&actor, &chair, 0));
    Unseat(&actor);
    assert(actor.stops == 0 && actor.sits == 0);
    RE::Proc chairProc{nullptr, {&chair}};
    actor.currentProcess = &chairProc;
    assert(!Seat(&actor, &frame, 0));
    actor.in = true;
    Unseat(&actor);
    assert(actor.stops == 0);
    actor.in = false;
    Unseat(&actor);
    chairProc.occupied = {};
    assert(Seat(&actor, &chair, 0) && actor.stops == 1 && actor.sits == 1);

    RE::TESObjectARMO a(40), b(30), runtime(0xFF000020), shirt(50, false), spare(60);
    RE::Stack worn{true}, stored{false}, both{false, {&worn}};
    RE::Inventory inv{{{&a, {&both}}, {&b, {&worn}}, {&runtime, {&worn}},
                       {&shirt, {&worn}}, {&spare, {&stored}}}};
    player.inventoryList = &inv;
    player.in = true;
    Tick();
    assert(sent.size() == 1 && sent[0].inArmor && sent[0].count == 2);
    assert(!UsingLocalFrame());
    assert(sent[0].pieces[0] == 30 && sent[0].pieces[1] == 40);
    proc.occupied = {};
    middle.currentFurniture = {};
    Tick();
    assert(LocalPlayerUsingFrame(&frame) && !LocalPlayerUsingFrame(&reused));
    assert(!LocalPlayerUsingFrame(&other));
    assert(sent.size() == 1);
    Clock::t += std::chrono::seconds(5);
    Tick();
    assert(sent.size() == 2 && sent.back().inArmor);

    CoopPowerArmorMsg m{};
    m.senderId = Authority::MyId();
    m.inArmor = 1;
    OnPowerArmor(m);
    assert(g_reportedArmor.empty());
    m.senderId = 77;
    OnPowerArmor(m);
    assert(g_reportedArmor.at(77).in && g_reportedArmor.at(77).pieces.empty());
    m.count = 255;
    m.pieces[7] = 99;
    OnPowerArmor(m);
    assert(g_reportedArmor.at(77).pieces == std::vector<uint32_t>{99});
    auto logs = REX::logs;
    OnPowerArmor(m);
    assert(REX::logs == logs);
    m.inArmor = 0;
    OnPowerArmor(m);
    assert(g_reportedArmor.empty() && sent.size() == 2);

    m.inArmor = 1;
    OnPowerArmor(m);
    Reset();
    assert(g_reportedArmor.empty() && g_localFrame.current == 0);
    assert(!UsingLocalFrame());
    assert(!LocalPlayerUsingFrame(&frame));
    proc.occupied = {&frame};
    Tick();
    assert(sent.size() == 3 && sent.back().inArmor);
    OnPowerArmor(m);
    g_played.push_back(1);
    OnGameLoaded();
    assert(g_played.empty() && g_reportedArmor.empty() && g_localFrame.occupied == 0);
    assert(player.in && player.stops == 0 && player.sits == 0 && proc.occupied.ref == &frame);
    Tick();
    assert(sent.size() == 4 && sent.back().inArmor);
    player.in = false;
    assert(LocalPlayerUsingFrame(&frame));  // still exiting
    proc.occupied = {};
    middle.currentFurniture = {};
    assert(!LocalPlayerUsingFrame(&frame)); // immediately free, before Tick
    Tick();
    assert(sent.size() == 5 && !sent.back().inArmor && !sent.back().count);
    assert(g_localFrame == FrameStatus{});

    // Inventory protection works independently of remote outfit reporting.
    Coop::GetSettings().equipment = false;
    player.in = true;
    middle.currentFurniture = {&other};
    Tick();
    middle.currentFurniture = {};
    assert(LocalPlayerUsingFrame(&other) && !LocalPlayerUsingFrame(&frame));
    OnGameLoaded();
    assert(!LocalPlayerUsingFrame(&other));
    proc.occupied = {&frame};
    middle.currentFurniture = {&other};
    Tick();
    proc.occupied = {};
    middle.currentFurniture = {};
    assert(!LocalPlayerUsingFrame(&other) && !LocalPlayerUsingFrame(&frame));
    assert(sent.size() == 5);
}
"""
run_check(cpp, "armor-state-")
print("Power armor status, local frame protection, seating and resets passed")
