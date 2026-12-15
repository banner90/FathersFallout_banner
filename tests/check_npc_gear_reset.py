"""Compile the NPC equipment cache paths with a fake clock and reusable reference handles."""
from pathlib import Path

from msvc_check import run_check

source = (Path(__file__).resolve().parents[1] / "client-ng/src/sync/CoopSync.cpp").read_text(encoding="utf-8")


def section(a, b):
    start = source.index(a)
    return source[start:source.index(b, start)]


for callback in [section("void OnGameLoaded()", "void OnDisconnected()"),
                 section("void OnDisconnected()", "bool GetPlayerVitals(")]:
    assert "ResetReferenceCaches();" in callback and "g_npcOwners.clear();" in callback
assert "TrackNpcOwner(actor, ownerId, formId);" in section("void ApplyNpcHealth(", "if (static_cast")
assert "OnNpcEquipment(*m);" in source
assert "if (StaleReferenceMessage(item.type, item.receivedAt)) return;" in section(
    "void Dispatch(CoopInboxItem& item)", "void DispatchOne(const CoopInboxItem& item)")
network = (Path(__file__).resolve().parents[1] / "client-ng/src/network/NetworkClient.h").read_text(encoding="utf-8")
enum_start = network.index("enum class MessageType :")
message_type = network[enum_start:network.index("};", enum_start) + 2]

cpp = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <unordered_map>
#include <vector>

using namespace std::chrono_literals;
struct Clock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{100s};
    static time_point now(){return t;}
};
namespace RE {
struct Actor;
struct ObjectRefHandle {
    unsigned id{};
    static inline std::unordered_map<unsigned,Actor*> live;
    struct Ref { Actor* ptr; Actor* get() const {return ptr;} };
    Ref get() const {return {live.contains(id)?live.at(id):nullptr};}
};
struct Actor {
    uint32_t local;
    unsigned handle;
    ObjectRefHandle GetHandle(){ ObjectRefHandle::live[handle]=this; return {handle}; }
    uint32_t GetFormID() const {return local;}
    bool IsDead(bool) const {return false;}
    bool Get3D() const {return true;}
};
}
RE::Actor* current=nullptr;
template<class T> T* LookupForm(uint32_t id){return current && id==current->local ? current : nullptr;}
namespace REX {template<class... T> void INFO(T...) {}}
namespace Authority {bool IOwn(RE::Actor*){return false;}}
namespace DynamicActors {RE::Actor* ResolveNpc(uint32_t,uint32_t){return current;}}
constexpr unsigned kMaxItemMods=4;
struct CoopModEntry {uint32_t modFormId{}; unsigned index{};};
struct CoopNpcEquipmentMsg {
    uint32_t senderId=5,npcFormId=71;
    uint8_t count=1,numWeaponMods{};
    uint32_t forms[24]{101},weaponFormId{};
    CoopModEntry weaponMods[kMaxItemMods]{};
};
""" + section("struct NpcOwner {", "// Keeps bodies alive") + section("struct Worn\n", "bool IsWeapon(") + r"""
Worn ReadWorn(RE::Actor*){return {{101}};}
std::vector<uint32_t> ModKey(uint32_t f,const CoopModEntry*,uint8_t){return {f};}
""" + section("std::vector<uint32_t> WornKey(", "// Owner side, once a second") + \
    section("void OnNpcEquipment(", "// Mirror side:") + \
    section("bool TakeNpcRedraw(", "void ApplyNpcHealth(") + message_type + \
    section("bool StaleReferenceMessage(", "void Dispatch(CoopInboxItem& item)") + r"""
void receive(const CoopNpcEquipmentMsg& msg,Clock::time_point at){
    if (!StaleReferenceMessage(MessageType::CoopNpcEquipment,at)) OnNpcEquipment(msg);
}
bool send(RE::Actor* a){
    auto now=Clock::now();
    do {
""" + section("const Worn w = ReadWorn(a);", "CoopNpcEquipmentMsg msg{};") + r"""
        return true;
    } while(false);
    return false;
}
int apply(){
    int done=0;
    auto now=Clock::now();
""" + section("for (auto& [key, want] : g_npcWornWant)", "const Worn cur = ReadWorn(a);") + r"""
        applied=std::move(wantKey);
    }
    return done;
}
int main(){
    constexpr uint32_t id=0xff001970;
    RE::Actor original{id,1}, replacement{id,2};
    current=&original;
    CoopNpcEquipmentMsg packet{};
    auto before=Clock::now();
    receive(packet,before);
    TrackNpcOwner(current,5,71);
    assert(apply()==1 && apply()==0);
    g_npcRedrawAt[id]=before+800ms;
    assert(!TakeNpcRedraw(id));
    Clock::t+=800ms;
    TrackNpcOwner(current,5,71);
    assert(TakeNpcRedraw(id) && !TakeNpcRedraw(id) && !apply());

    // One local actor can change source even when the player ID stays the same.
    packet.npcFormId=72;
    receive(packet,Clock::now());
    g_npcWornApplied.clear();
    g_npcWornWant.erase(NpcEquipmentKey(5,71));
    assert(!apply());
    packet.npcFormId=71;
    receive(packet,Clock::now());
    assert(apply()==1);
    g_npcRedrawAt[id]=Clock::now();
    TrackNpcOwner(current,5,72);
    assert(!g_npcWornWant.contains(NpcEquipmentKey(5,71)) && !TakeNpcRedraw(id));
    assert(g_npcWornWant.size()==1 && apply()==1);
    packet.senderId=8; packet.npcFormId=72;
    receive(packet,Clock::now());
    TrackNpcOwner(current,8,72);
    assert(!g_npcWornWant.contains(NpcEquipmentKey(5,72)) && apply()==1);

    // No equipment or delayed animation on a replacement before a fresh binding.
    g_npcRedrawAt[id]=Clock::now();
    current=&replacement;
    ++packet.forms[0];
    receive(packet,Clock::now());
    assert(!TakeNpcRedraw(id) && !apply());
    TrackNpcOwner(current,8,72);
    assert(g_npcWornWant.empty() && g_npcWornApplied.empty());
    receive(packet,Clock::now());
    assert(apply()==1);

    // Release must not clear unrelated sources, even with the same incoming FormID.
    packet.senderId=9;
    receive(packet,Clock::now());
    g_npcRedrawAt[id]=Clock::now();
    g_npcWornSent[id]={};
    ReleaseNpcMirror(id);
    assert(!g_npcOwners.contains(id) && !g_npcWornApplied.contains(id) && !g_npcWornSent.contains(id));
    assert(!g_npcRedrawAt.contains(id) && g_npcWornWant.size()==1 && g_npcWornWant.contains(NpcEquipmentKey(9,72)));
    assert(send(current) && !send(current));
    RE::ObjectRefHandle::live.erase(current->handle);
    current->handle=3;  // even the same address can get a new handle
    assert(send(current) && !send(current));
    Clock::t+=10s;
    assert(send(current));

    TrackNpcOwner(current,9,72);
    assert(apply()==1);
    g_npcRedrawAt[id]=Clock::now();
    g_npcWornSent[id]={};
    auto queued=Clock::now();
    Clock::t+=1ms;
    ResetReferenceCaches();
    g_npcOwners.clear();
    assert(g_npcWornSent.empty() && g_npcWornWant.empty() && g_npcWornApplied.empty() && g_npcRedrawAt.empty());
    for(auto type : {MessageType::CoopBuildRemoved,MessageType::CoopWorldSnapshot,MessageType::CoopWireRemoved,
                     MessageType::CoopRefsHidden,MessageType::CoopFurniture,MessageType::CoopEquipment,
                     MessageType::CoopPowerArmor,MessageType::CoopWorkerAssigned,MessageType::CoopNpcEquipment}){
        assert(StaleReferenceMessage(type,queued));
        assert(!StaleReferenceMessage(type,Clock::now()));
    }
    assert(!StaleReferenceMessage(MessageType::CoopHello,queued));
    assert(!StaleReferenceMessage(MessageType::CoopWorldReq,queued));
    receive(packet,queued);
    TrackNpcOwner(current,9,72);
    assert(g_npcWornWant.empty() && !apply());
    receive(packet,Clock::now());
    assert(apply()==1 && !apply());
    std::puts("NPC gear passed: source handoff, release, reused IDs, resend, redraw, reset and queued snapshots");
}
"""
run_check(cpp, "npc-gear-")
