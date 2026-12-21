"""Exercise the real NetworkClient against an in-memory transport. No game or server required."""
from pathlib import Path

from msvc_check import run_check

network = Path(__file__).resolve().parents[1] / "client-ng/src/network"


def client_file(name):
    # Supply only the external APIs below. Keep the actual class, wire structs and method bodies.
    source = (network / name).read_text(encoding="utf-8")
    return "\n".join(line for line in source.splitlines()
                     if not line.startswith(('#include "', '#include <steam/'))) + "\n"


cpp = r"""
#define _CRT_SECURE_NO_WARNINGS
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <utility>
#include <vector>
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "FAILED at %d: %s\n", __LINE__, #x); std::exit(1); } } while (false)

namespace REX { void INFO(auto&&...) {} void WARN(auto&&...) {} void ERROR(auto&&...) {} }
namespace F4MP::Wars { uint32_t ProtocolOffset() { return 0; } }
namespace F4MP::LoadOrder {
    uint32_t ToLocal(uint32_t, uint32_t form) { return form; }
    void Forget(uint32_t) {}
}

using HSteamNetConnection = uint32_t;
constexpr HSteamNetConnection k_HSteamNetConnection_Invalid = 0;
enum ESteamNetworkingConnectionState {
    k_ESteamNetworkingConnectionState_Connected = 3,
    k_ESteamNetworkingConnectionState_ClosedByPeer = 4,
    k_ESteamNetworkingConnectionState_ProblemDetectedLocally = 5
};
struct SteamNetConnectionStatusChangedCallback_t {
    HSteamNetConnection m_hConn;
    struct {
        ESteamNetworkingConnectionState m_eState;
        int m_eEndReason;
        char m_szEndDebug[128];
    } m_info;
    ESteamNetworkingConnectionState m_eOldState;
};
struct SteamNetworkingMessage_t {
    HSteamNetConnection m_conn;
    void* m_pData;
    int m_cbSize;
    bool released = false;
    void Release() { CHECK(!released); released = true; }
};
struct SteamNetworkingIPAddr { void Clear() {} bool ParseString(const char*) { return true; } };
using SteamNetworkingErrMsg = char[128];
bool GameNetworkingSockets_Init(void*, SteamNetworkingErrMsg&) { return true; }
void GameNetworkingSockets_Kill() {}
enum {
    k_ESteamNetworkingConfig_IP_AllowWithoutAuth,
    k_ESteamNetworkingConfig_FakePacketLag_Send, k_ESteamNetworkingConfig_FakePacketLag_Recv,
    k_ESteamNetworkingConfig_FakePacketLoss_Send, k_ESteamNetworkingConfig_FakePacketLoss_Recv,
    k_ESteamNetworkingConfig_FakePacketJitter_Send_Avg, k_ESteamNetworkingConfig_FakePacketJitter_Send_Max,
    k_ESteamNetworkingConfig_FakePacketJitter_Send_Pct
};

using Callback = void (*)(SteamNetConnectionStatusChangedCallback_t*);
Callback callback = nullptr;
struct ISteamNetworkingUtils {
    void SetGlobalCallback_SteamNetConnectionStatusChanged(Callback cb) { callback = cb; }
    void SetGlobalConfigValueInt32(int, int) {}
    void SetGlobalConfigValueFloat(int, float) {}
};
ISteamNetworkingUtils* SteamNetworkingUtils() { static ISteamNetworkingUtils utils; return &utils; }

struct ISteamNetworkingSockets {
    HSteamNetConnection handle = 0;
    SteamNetworkingMessage_t* pending = nullptr;
    std::vector<HSteamNetConnection> closed, sent;
    void (*onReceive)() = nullptr;
    HSteamNetConnection ConnectByIPAddress(const SteamNetworkingIPAddr&, int, void*) { return ++handle; }
    void RunCallbacks() {}
    void CloseConnection(HSteamNetConnection h, int, const char*, bool) { closed.push_back(h); }
    void SendMessageToConnection(HSteamNetConnection h, const void*, uint32_t, int, int64_t*) { sent.push_back(h); }
    int ReceiveMessagesOnConnection(HSteamNetConnection h, SteamNetworkingMessage_t** out, int) {
        if (!pending) return 0;
        CHECK(pending->m_conn == h);
        *out = std::exchange(pending, nullptr);
        if (onReceive) std::exchange(onReceive, nullptr)();
        return 1;
    }
} transport;
ISteamNetworkingSockets* SteamNetworkingSockets() { return &transport; }

namespace Network::SteamLink {
    int state = 1;
    void (*onState)() = nullptr;
    bool Init() { return true; }
    bool OnGnsStatus(SteamNetConnectionStatusChangedCallback_t*) { return false; }
    uint64_t FindHost(const std::string&, std::string& name, std::string&) { name = "Friend"; return 42; }
    HSteamNetConnection Connect(uint64_t) { return ++transport.handle; }
    void RunCallbacks() {}
    int State(HSteamNetConnection, std::string&) {
        if (onState) std::exchange(onState, nullptr)();
        return state;
    }
    void Close(HSteamNetConnection h) { transport.closed.push_back(h); }
    bool Send(HSteamNetConnection h, const void*, uint32_t, int) { transport.sent.push_back(h); return true; }
    int Receive(HSteamNetConnection h, SteamNetworkingMessage_t** out, int n) {
        return transport.ReceiveMessagesOnConnection(h, out, n);
    }
}
"""
cpp += client_file("NetworkClient.h") + client_file("NetworkClient.cpp")
cpp += r"""
using namespace Network;
auto& net = NetworkClient::GetInstance();
constexpr auto connected = k_ESteamNetworkingConnectionState_Connected;
constexpr auto closed = k_ESteamNetworkingConnectionState_ClosedByPeer;
constexpr auto dropped = k_ESteamNetworkingConnectionState_ProblemDetectedLocally;
void notify(HSteamNetConnection h, ESteamNetworkingConnectionState state) {
    SteamNetConnectionStatusChangedCallback_t event{};
    event.m_hConn = h;
    event.m_info.m_eState = state;
    event.m_info.m_eEndReason = 5003;
    std::strcpy(event.m_info.m_szEndDebug, "Connection dropped");
    callback(&event);
}
void accept(uint32_t id, uint32_t flags, int bytes = sizeof(ConnectionAcceptedMsg)) {
    const int size = sizeof(MessageHeader) + bytes;
    struct Packet { MessageHeader header; ConnectionAcceptedMsg payload; };
    Packet packet{{MessageType::ConnectionAccepted, uint32_t(size), 1}, {id, 2, 100, flags}};
    SteamNetworkingMessage_t msg{transport.handle, &packet, size};
    transport.pending = &msg;
    net.PumpMessages();
    CHECK(!transport.pending && msg.released);
}
void stagePacket(HSteamNetConnection connection) {
    struct Packet { MessageHeader header; CoopQuestStageMsg payload; };
    Packet packet{{MessageType::CoopQuestStage, uint32_t(sizeof(Packet)), 1}, {42,123,50,0,0}};
    SteamNetworkingMessage_t msg{connection, &packet, int(sizeof(Packet))};
    transport.pending = &msg;
    net.PumpMessages();
    CHECK(!transport.pending && msg.released);
}
void offline(bool connecting) {
    CHECK(!net.IsConnected() && net.ActiveSession() == 0 && net.GetPlayerId() == 0);
    CHECK(net.IsConnecting() == connecting);
}
void reopen() {
    net.Disconnect();
    offline(false);
    CHECK(net.Connect("127.0.0.1"));
    offline(true);
}
int main() {
    CHECK(net.Initialize() && callback);
    offline(false);
    CHECK(net.Connect("127.0.0.1"));
    const auto first = transport.handle;
    notify(first, connected);
    CHECK(transport.sent.size() == 1 && transport.sent.back() == first);
    offline(true);
    accept(68, kAcceptDedicated, kConnectionAcceptedV1Size - 1);
    offline(true);
    accept(68, kAcceptDedicated);
    const auto a = net.ActiveSession();
    CHECK(a != 0 && net.IsConnected() && !net.IsConnecting() && net.GetPlayerId() == 68);
    CHECK(net.ServerIsDedicated() && !net.ServerMadeMeHost());
    accept(68, kAcceptDedicated);
    accept(99, kAcceptDedicated | kAcceptYouHost);
    CHECK(net.ActiveSession() == a && net.GetPlayerId() == 68 && !net.ServerMadeMeHost());

    // A delayed close or handshake from the manually closed connection cannot touch its replacement.
    stagePacket(first);
    CHECK(net.DrainCoopInbox().size()==1);
    stagePacket(first);
    reopen();
    const auto second = transport.handle;
    notify(first, dropped);
    offline(true);
    accept(68, kAcceptDedicated | kAcceptYouHost);
    const auto b = net.ActiveSession();
    CHECK(b > a && net.GetPlayerId() == 68 && net.ServerMadeMeHost());
    CHECK(net.DrainCoopInbox().empty());
    notify(first, connected);
    notify(first, closed);
    CHECK(net.ActiveSession() == b && net.GetLastError().empty());
    CHECK(transport.sent.size() == 1 && transport.closed.size() == 1 && transport.closed.back() == first);

    stagePacket(second);
    notify(second, dropped);
    CHECK(net.DrainCoopInbox().empty());
    offline(false);
    CHECK(!net.LastCloseWasAttempt() && net.GetLastError() == "Connection dropped");
    CHECK(transport.closed.back() == second);
    CHECK(net.Connect("127.0.0.1"));
    accept(68, kAcceptDedicated, kConnectionAcceptedV1Size);
    const auto c = net.ActiveSession();
    CHECK(c > b && net.GetPlayerId() == 68 && !net.ServerIsDedicated() && !net.ServerMadeMeHost());
    notify(second, dropped);
    CHECK(net.ActiveSession() == c && net.GetLastError().empty() && transport.closed.size() == 2);
    notify(transport.handle, closed);
    offline(false);
    CHECK(!net.LastCloseWasAttempt());

    // Reproduce cancellation after receive selected a packet, before the client dispatches it.
    CHECK(net.Connect("127.0.0.1"));
    transport.onReceive = [] { net.Disconnect(); };
    accept(68, kAcceptDedicated);
    offline(false);
    CHECK(net.Connect("127.0.0.1"));
    transport.onReceive = reopen;
    accept(68, kAcceptDedicated);
    offline(true);
    notify(transport.handle, dropped);
    offline(false);
    CHECK(net.LastCloseWasAttempt());

    // The Steam status query can return a stale close after a new IP connection was opened.
    CHECK(net.Connect("steam:42"));
    SteamLink::state = connected;
    accept(68, kAcceptDedicated);
    const auto d = net.ActiveSession();
    CHECK(d > c && net.IsSteam() && net.GetPlayerId() == 68);
    SteamLink::state = dropped;
    SteamLink::onState = reopen;
    net.PumpMessages();
    offline(true);
    CHECK(!net.IsSteam() && net.GetLastError().empty());
    accept(68, kAcceptDedicated);
    CHECK(net.ActiveSession() > d && net.GetPlayerId() == 68);
    // The transport picked the old packet before a rapid rejoin, even with the same player ID.
    const auto e = net.ActiveSession();
    transport.onReceive = [] { reopen(); accept(68, kAcceptDedicated); };
    stagePacket(transport.handle);
    CHECK(net.ActiveSession() > e && net.DrainCoopInbox().empty());
    stagePacket(transport.handle);
    CHECK(net.DrainCoopInbox().size()==1);
    net.Shutdown();
    offline(false);
    std::puts("PASS NetworkClient: acceptance, duplicates, reconnect, stale packets and IP/Steam callbacks");
}
"""
run_check(cpp, "network-session-")
