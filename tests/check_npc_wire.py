"""Offline MSVC check for NPC packet compatibility with the unchanged Update 30 relay."""
from pathlib import Path
from msvc_check import run_check

root = Path(__file__).resolve().parents[1]
server = root / "server/src/Network"
if not __debug__:
    raise RuntimeError("Run without -O")


def declarations(path, namespace):
    header = path.read_text(encoding="utf-8")
    enum = header.index("enum class MessageType")
    version = header.index("constexpr uint32_t PROTOCOL_VERSION")
    start = header.index("constexpr uint8_t kNpcWeaponDrawn")
    end = header.index("\n};", header.index("struct NpcStateMsg", start)) + 3
    assert header.index("#pragma pack(push, 1)") < start < end < header.index("#pragma pack(pop)")
    return "\n".join((
        "namespace " + namespace + " {",
        header[enum:header.index("\n};", enum) + 3],
        header[version:header.index(";", version) + 1],
        "#pragma pack(push, 1)", header[start:end], "#pragma pack(pop)",
        "static_assert(PROTOCOL_VERSION == 17 && static_cast<int>(MessageType::NpcState) == 50);",
        "static_assert(kNpcWeaponDrawn == 1 && kNpcRunning == 2 && kNpcCompanion == 4);",
        "static_assert(sizeof(NpcStateMsg) == 36 && alignof(NpcStateMsg) == 1);",
        "}",
    ))


# Freeze offsets against the old wire format even if both headers change together.
fields = {"formId": 0, "x": 4, "y": 8, "z": 12, "angleZ": 16, "speed": 20, "isMoving": 24,
          "isSneaking": 25, "isDead": 26, "flags": 27, "health": 28, "ownerId": 32}
source = (server / "GameServer.cpp").read_text(encoding="utf-8")
start = source.index("void GameServer::HandleNpcState(")
relay = source[start:source.index("\n}", start) + 2]
cpp = r"""
#include <bit>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <unordered_map>
"""
cpp += declarations(root / "client-ng/src/network/NetworkClient.h", "Client") + "\n"
cpp += declarations(server / "GameServer.h", "Server") + "\n"
for field, offset in fields.items():
    for side in ("Client", "Server"):
        cpp += f"static_assert(offsetof({side}::NpcStateMsg, {field}) == {offset});\n"

cpp += r"""
static_assert(Client::kNpcDown == 8 && Client::kNpcLifeKnown == 16 && Client::kNpcLifePending == 32);
namespace Server {
using HSteamNetConnection = unsigned;
struct GameServer {
    struct ClientInfo { uint32_t id; };
    std::mutex m_clientsMutex;
    std::unordered_map<unsigned, ClientInfo> m_clients{{7, {39}}};
    int forwarded = 0;
    NpcStateMsg last{};
    void BroadcastMessage(MessageType type, const void* data, size_t bytes, uint32_t except) {
        assert(type == MessageType::NpcState && bytes == sizeof(last) && except == 39);
        std::memcpy(&last, data, bytes);
        ++forwarded;
    }
    void HandleNpcState(HSteamNetConnection, const NpcStateMsg*);
};
""" + relay + r"""
}
int main() {
    Server::GameServer relay;
    // All flag values include legacy packets and unrecognized future bits.
    for (int flags = 0; flags < 256; ++flags) {
        for (int dead = 0; dead < 2; ++dead) {
            Client::NpcStateMsg packet{0xff003da2u, -0.5f, 12.f, 3.f, 1.25f, 16.f,
                                       true, false, dead != 0, static_cast<uint8_t>(flags), 21.5f, 39};
            const auto wire = std::bit_cast<Server::NpcStateMsg>(packet);
            relay.HandleNpcState(7, &wire);
            assert(relay.forwarded == flags * 2 + dead + 1);
            assert(std::memcmp(&relay.last, &packet, sizeof(packet)) == 0);
        }
    }
    const auto other = relay.last;
    relay.HandleNpcState(99, &other);
    assert(relay.forwarded == 512);
    std::puts("PASS NPC protocol 17: 36 bytes, 12 offsets, 512 unchanged payloads, unknown peer ignored");
}
"""

run_check(cpp, "wire-check-")
