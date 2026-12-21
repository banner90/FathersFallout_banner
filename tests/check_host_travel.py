"""Compile the actual host-travel code and replay stalled frames with a controlled session."""
from pathlib import Path

from msvc_check import run_check

source = (Path(__file__).resolve().parents[1] / "client-ng/src/main.cpp").read_text(encoding="utf-8")
start = source.index('    // ---- "Go to host":')
travel = source[start:source.index("    // ---- Co-op characters:", start)]
start = source.index("    bool QuestTravelPending()\n")
travel += source[start:source.index("    bool Explosions::Transitioning()", start)]
assert "TickHostTravel(travelSession, remotes);" in source[source.index("    static void BodiesSync()\n"):]
assert "MaybeTravelOnJoin();" not in source and "AddTask(" not in travel
assert 'if (ImGuiMCP::Button("Teleport to host")) GoToHost();' in source
assert 'if (std::erase(lines, "f4mp:gotohost")) GoToHost(false);' in source
assert "ResetHostTravel();" in source[source.index("if (a_msg->type == F4SE::MessagingInterface::kPostLoadGame)"):]
travel = travel.replace("using TravelClock = std::chrono::steady_clock;", "using TravelClock = FakeClock;")

cpp = r"""
#include <atomic>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <format>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>
using namespace std::chrono_literals;
#undef assert
#define assert(x) do { if (!(x)) { std::fprintf(stderr, "FAILED at %d: %s\n", __LINE__, #x); std::exit(1); } } while (false)
struct FakeClock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{};
    static auto now() { return t; }
};
namespace Network {
    struct PlayerPositionMsg { uint32_t cellId; float x, y, z, angleZ; };
    struct NetworkClient {
        uint64_t session = 0;
        std::unordered_map<uint32_t, PlayerPositionMsg> peers;
        uint64_t ActiveSession() const { return session; }
        auto GetRemotePlayers() { return peers; }
        static NetworkClient& GetInstance() { static NetworkClient net; return net; }
    };
}
auto& net = Network::NetworkClient::GetInstance();
uint32_t host = 67, localSpace = 60;
bool hosting = false, g_inIntro = false, loading = false;
bool settled = true, downed = false, wars = false;
bool dropBeforeTravel = false;
size_t dropAfter = 0, arrivals = 0;
std::vector<std::string> commands;
bool IsHost() { return hosting; }
int settleSeconds = 0;
bool SettledFor(int seconds) { settleSeconds = seconds; return settled; }
std::mutex g_fastTravelLock;
struct { bool active = false; } g_travel;
void Notify(std::string) {}
namespace Wars { bool Mode() { return wars; } }
namespace Authority {
    uint32_t HostId() { return host; }
    uint32_t LocalSpace() { return localSpace; }
    uint32_t LocalSpaceAtomic() { return localSpace; }
}
namespace Downed { bool IsDown() { return downed; } }
namespace REX { void INFO(auto&&...) {} void WARN(auto&&...) {} }
namespace RE {
    struct TESForm {
        virtual ~TESForm() = default;
        template<class T> T* As() { return dynamic_cast<T*>(this); }
        static TESForm* GetFormByID(uint32_t);
    };
    struct TESObjectCELL : TESForm { const char* GetFormEditorID() { return "TestRoom"; } };
    struct TESWorldSpace : TESForm { std::string editorID = "Commonwealth"; };
    TESForm* TESForm::GetFormByID(uint32_t id) {
        static TESWorldSpace world; static TESObjectCELL cell;
        if (id == 60) return &world;
        if (id == 12) return &cell;
        return nullptr;
    }
    struct PlayerCharacter {
        struct Point { float x, y, z; } pos;
        Point GetPosition() { return pos; }
        static PlayerCharacter* GetSingleton() { static PlayerCharacter p{}; return &p; }
    };
    struct UI {
        bool GetMenuOpen(const char*) { return loading; }
        static UI* GetSingleton() { static UI ui; return &ui; }
    };
    namespace Console {
        void ExecuteCommand(const char* c) {
            commands.emplace_back(c);
            if (commands.size() == dropAfter) net.session = 0;
        }
    }
    namespace SendHUDMessage {
        void ShowHUDMessage(std::string msg, const char*, bool, bool) {
            if (msg.find("you're next") != std::string::npos) ++arrivals;
            if (dropBeforeTravel) net.session = 0;
        }
    }
}
""" + travel + r"""
void tick() {
    const auto peers = net.peers;
    TickHostTravel(net.session, peers);
}
auto& player = *RE::PlayerCharacter::GetSingleton();
uint64_t nextSession = 0;
void setup(bool autoTravel = false) {
    ResetHostTravel();
    g_travelOnJoin = autoTravel;
    host = 67; localSpace = 60;
    hosting = wars = g_inIntro = downed = loading = dropBeforeTravel = false;
    settled = true; dropAfter = arrivals = 0;
    player.pos = {};
    net.session = ++nextSession;
    net.peers = {{67, {60, 18929, 1389, 776, 0}}};
    commands.clear();
    tick();
}
void start() {
    setup();
    assert(GoToHost() && TravelBusy());
    tick();
    assert(commands.size() == 1 && commands[0] == "cow Commonwealth 4 0");
    player.pos = {18929, 1389, 776};
}
int main() {
    // Host and guests both wait after a load and while fast travel releases bodies.
    for (bool asHost : {false, true}) {
        setup(); hosting = asHost;
        settled = false; assert(QuestTravelPending() && settleSeconds == 5);
        settled = true; assert(!QuestTravelPending());
        g_travel.active = true; assert(QuestTravelPending());
        g_travel.active = false; assert(!QuestTravelPending());
    }
    // Check the window between a ready auto-trip and the next body tick.
    setup(); g_travelOnJoin = true; assert(QuestTravelPending());
    hosting = true; assert(!QuestTravelPending()); hosting = false;
    wars = true; assert(!QuestTravelPending()); wars = false;
    g_inIntro = true; assert(!QuestTravelPending()); g_inIntro = false;
    downed = true; assert(!QuestTravelPending()); downed = false;
    host = 0; assert(!QuestTravelPending()); host = 67;
    localSpace = 0; assert(!QuestTravelPending()); localSpace = 60;
    net.peers[67].cellId = 0; assert(!QuestTravelPending());
    net.peers.clear(); assert(!QuestTravelPending());
    net.peers[67] = {12, 18929, 1389, 776, 0};
    assert(QuestTravelPending()); tick(); assert(QuestTravelPending());
    tick(); assert(QuestTravelPending());
    FakeClock::t += 2s; localSpace = 12; player.pos = {18929,1389,776};
    tick(); assert(QuestTravelPending()); tick(); assert(!QuestTravelPending());
    // Do not inherit a stale manual trip on disconnect or reconnect, even before a body tick.
    setup(); assert(GoToHost() && QuestTravelPending());
    net.session = 0; assert(!QuestTravelPending());
    net.session = ++nextSession; assert(!QuestTravelPending());
    setup(); g_travelOnJoin = true; net.session = 0; assert(!QuestTravelPending());

    // A long load stalls main-thread updates for 112.3 s.
    start(); FakeClock::t += 92971ms; net.session = 0;
    FakeClock::t += 19335ms; tick();
    assert(commands.size() == 1 && !arrivals && !TravelBusy() && !GoToHost());

    // Same long load with a live connection, plus the two successful shorter loads.
    for (auto age : {112306ms, 36299ms, 26029ms}) {
        start(); loading = true; FakeClock::t += age; tick();
        assert(commands.size() == 1 && !arrivals && TravelBusy());
        loading = false; net.peers[67].x += 70; tick(); tick();
        assert(commands.size() == 4 && arrivals == 1 && !TravelBusy());
        assert(commands[1].starts_with("player.setpos x 19119"));
    }
    // No load, position changes or success after disconnect, stale session, supersession or expiry.
    setup(); assert(GoToHost()); net.session = 0; tick(); assert(commands.empty() && !arrivals);
    setup(); assert(GoToHost()); net.session = ++nextSession; tick(); assert(commands.empty());
    setup(); assert(GoToHost()); FakeClock::t += 11s; tick(); assert(commands.empty() && !TravelBusy());
    setup(); assert(GoToHost()); dropBeforeTravel = true; tick(); assert(commands.empty());
    setup(); assert(GoToHost()); host = 66; tick(); assert(commands.empty());
    setup(); assert(GoToHost()); net.peers[67].cellId = 12; tick(); assert(commands.empty());
    setup(); assert(GoToHost()); net.peers.clear(); tick(); assert(commands.empty());
    setup(); assert(GoToHost()); ResetHostTravel(); tick(); assert(commands.empty());
    for (int change = 0; change < 8; ++change) {
        start(); FakeClock::t += 2s;
        switch (change) {
            case 0: net.session = ++nextSession; break;  // IDs reused without an intervening tick
            case 1: host = 66; break;
            case 2: net.peers.clear(); break;
            case 3: net.peers[67].cellId = 12; break;
            case 4: hosting = true; break;
            case 5: FakeClock::t += 6min; break;
            case 6: ResetHostTravel(); break;
            case 7: wars = true; break;
        }
        tick(); tick(); assert(commands.size() == 1 && !arrivals && !TravelBusy());
    }
    start(); const auto stale = g_requestedTrip;
    FakeClock::t += 2s; assert(GoToHost()); EndTrip(stale);
    assert(!CurrentTrip(stale) && TravelBusy()); tick();
    assert(commands.size() == 1 && !arrivals);
    FakeClock::t += 2s; tick(); assert(!arrivals); tick(); assert(commands.size() == 4 && arrivals == 1);
    for (size_t i : {2, 3, 4}) {
        start(); dropAfter = i; FakeClock::t += 2s; tick(); tick();
        assert(commands.size() == i && !arrivals);
    }
    start(); FakeClock::t += 2s; localSpace = 12; tick(); assert(commands.size() == 1);
    localSpace = 60; player.pos = {}; tick(); assert(commands.size() == 1 && !arrivals);
    FakeClock::t += 5s; tick(); assert(!TravelBusy());
    player.pos = {18929,1389,776}; tick(); assert(commands.size() == 1 && !arrivals);

    // Automatic travel still waits for a settled area, skips distant exteriors and accepts interiors.
    setup(true); tick(); assert(commands.empty() && !TravelBusy());
    setup(); g_travelOnJoin = true; settled = false; net.peers[67].cellId = 12; tick();
    assert(commands.empty()); settled = true; tick(); tick();
    assert(commands.size() == 1 && commands[0] == "coc TestRoom");
    FakeClock::t += 2s; localSpace = 12; player.pos = {18929,1389,776}; tick(); tick();
    assert(commands.size() == 4 && arrivals == 1);
    setup(); g_travelOnJoin = true; downed = true; tick(); assert(!TravelBusy());
    assert(GoToHost(false)); downed = false; tick(); assert(commands.size() == 1);

    // A rejected world change cannot suppress explosions for six minutes.
    setup(); net.peers[67].cellId=12; tick(); assert(GoToHost()); tick();
    loading=true; FakeClock::t+=95s; tick(); assert(TravelBusy());
    loading=false; settled=false; tick(); assert(TravelBusy());
    settled=true; FakeClock::t+=5s; tick(); assert(!TravelBusy() && !arrivals && commands.size()==1);
    setup(); net.peers[67].cellId=12; tick(); assert(GoToHost()); tick();
    FakeClock::t+=5s; tick(); assert(!TravelBusy() && !arrivals);

    // No movement even though all three setpos commands ran.
    setup(); net.peers[67].x=1000; tick(); assert(GoToHost()); tick();
    FakeClock::t+=2s; tick(); tick(); assert(commands.size()==3 && TravelBusy() && !arrivals);
    FakeClock::t+=3s; tick(); assert(!TravelBusy() && !arrivals && commands.size()==3);
    start(); FakeClock::t+=2s; tick(); assert(!arrivals);
    net.session=0; tick(); assert(!TravelBusy() && !arrivals);
    std::puts("Host travel: stalled loads, reconnects, stale requests, host/space changes, HUD, auto and respawn passed");
}
"""
run_check(cpp, "host-travel-")
