"""Exercise the production container messages and handlers with two simulated inventories."""
from msvc_check import root, run_check

src = root / "client-ng/src"
coop = (src / "sync/CoopSync.cpp").read_text(encoding="utf-8")
wire = (src / "network/NetworkClient.h").read_text(encoding="utf-8")
server = (root / "server/src/Network/GameServer.cpp").read_text(encoding="utf-8")


def section(text, first, last):
    start = text.index(first)
    return text[start:text.index(last, start)]


for field in ("oldContainerFormID", "newContainerFormID"):
    assert f"SendContainerChange(e.{field}, msg)" in coop
assert "RequestContainer(target, owner, ref)" in coop
assert "g_pendingSnapshot.clear()" in section(coop, "void OnGameLoaded()", "void OnDisconnected()")
assert "g_pendingSnapshot.clear()" in coop[coop.index("void OnDisconnected()"):]
stale = section(coop, "bool StaleReferenceMessage(", "void Dispatch(CoopInboxItem&")
for kind in ("CoopDynamicActor", "CoopContainerSnapshotReq", "CoopContainerSnapshot", "CoopContainerChange"):
    assert f"case MessageType::{kind}:" in stale

cpp = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <vector>
using namespace std::chrono_literals;
struct Clock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{};
    static time_point now() {return t;}
};
#pragma pack(push, 1)
""" + section(wire, "struct CoopModEntry {", "struct CoopWorldRefTakenMsg {") + \
    section(wire, "struct CoopContainerSnapshotReqMsg {", "struct CoopQuestStageMsg {") + r"""
#pragma pack(pop)
static_assert(offsetof(CoopContainerSnapshotReqMsg,requestId)==12 && sizeof(CoopContainerSnapshotReqMsg)==16);
static_assert(offsetof(CoopContainerSnapshotMsg,requesterId)==784 && sizeof(CoopContainerSnapshotMsg)==792);
constexpr uint32_t corpse = 0x61ad2;
enum class MessageType { CoopContainerChange, CoopContainerSnapshotReq, CoopContainerSnapshot };
namespace RE {
enum class ENUM_FORM_ID {kCONT, kNPC};
enum class ACTOR_LIFE_STATE {kDead, kAlive, kBleedout};
struct Actor {ACTOR_LIFE_STATE lifeState=ACTOR_LIFE_STATE::kDead;};
struct Base {
    ENUM_FORM_ID kind=ENUM_FORM_ID::kNPC;
    ENUM_FORM_ID GetFormType() const {return kind;}
};
struct TESBoundObject { uint32_t id = 1234; uint32_t GetFormID() const {return id;} };
struct Stack {int32_t count{}; std::shared_ptr<Stack> nextStack; std::shared_ptr<int> extra;};
struct Item {TESBoundObject* object; std::shared_ptr<Stack> stackData;};
struct Inventory {std::vector<Item> data;};
struct TESObjectREFR;
struct ObjectRefHandle {
    TESObjectREFR* p;
    auto get() const {return std::shared_ptr<TESObjectREFR>(std::shared_ptr<TESObjectREFR>(),p);}
};
struct TESObjectREFR {
    Inventory* inventoryList;
    Base base{};
    Actor actor{};
    Base* GetObjectReference(){return &base;}
    template<class T> T* As(){return base.kind==ENUM_FORM_ID::kNPC?&actor:nullptr;}
    uint32_t GetFormID() const {return corpse;}
    bool Get3D() const {return true;}
    bool IsDisabled() const {return false;}
    bool IsDeleted() const {return false;}
    int GetPosition() const {return 0;}
    ObjectRefHandle GetHandle(){return {this};}
    int32_t& number(){return inventoryList->data.at(0).stackData->count;}
    int32_t GetInventoryObjectCount(TESBoundObject*){return number();}
};
}
RE::TESBoundObject item{};
RE::Inventory a{{{&item,std::make_shared<RE::Stack>()}}}, b{{{&item,std::make_shared<RE::Stack>()}}};
RE::TESObjectREFR owner{&a},guest{&b},*active=&guest;
uint32_t source=0;
RE::TESObjectREFR* ResolveRef(uint32_t o,uint32_t ref){return o==source && ref==corpse?active:nullptr;}
template <class T> T* LookupForm(uint32_t f){return item.GetFormID()==f ? &item:nullptr;}
namespace Authority {
    uint32_t elected=87;
    uint32_t MyId(){return active==&owner?87:89;}
    bool IOwn(RE::TESObjectREFR* ref){return ref==&owner;}
    int SpaceOf(RE::TESObjectREFR*){return 1;}
    uint32_t OwnerOf(int,int){return elected;}
}
namespace DynamicActors {
    bool OwnerOf(uint32_t,uint32_t& id,uint32_t& ref){id=source;ref=corpse;return source!=0;}
}
namespace REX { template<class... A> void INFO(A...){} }
struct {int containerOps{},applied{};} g_stats;
void RemoveItems(RE::TESObjectREFR* dest,RE::TESBoundObject*,int n){dest->number()-=n;}
void AddItems(RE::TESObjectREFR* dest,RE::TESBoundObject*,int n){dest->number()+=n;}
bool AddModdedItem(RE::TESObjectREFR*,RE::TESBoundObject*,const CoopModEntry*,uint8_t){std::abort();}
uint8_t ReadMods(int*,CoopModEntry*){return 0;}
CoopContainerSnapshotReqMsg query{};
CoopContainerSnapshotMsg response{};
CoopContainerChangeMsg change{};
using HSteamNetConnection = uint32_t;
""" + section(wire, "struct CoopInboxItem {", "\n};") + "\n};\ntemplate <class T>\n" + \
    section(coop,"const T* As(const CoopInboxItem& item)", "template <class T>") + r"""
CoopInboxItem inbox{};
struct GameServer {
    struct Peer {uint32_t id;};
    std::mutex m_clientsMutex;
    std::unordered_map<uint32_t,Peer> m_clients{{1,{87}},{2,{89}}};
    void BroadcastMessage(MessageType type,const uint8_t* data,uint32_t size,uint32_t sender) {
        inbox.type=type;
        inbox.payload.assign(data,data+size);
        assert(sender==Authority::MyId());
    }
    void RelayCoop(HSteamNetConnection, MessageType, const void*, uint32_t);
} relay;
// Use the server's relay path up to its unrelated door/lock handling.
""" + section(server,"void GameServer::RelayCoop(", "// Update 29:") + r"""
}
template <class T> T roundTrip(MessageType type, T out) {
    inbox.payload.clear();
    relay.RelayCoop(active==&owner?1:2,type,&out,sizeof(out));
    const auto* result=As<T>(inbox);
    assert(result && inbox.type==type && result->senderId==Authority::MyId());
    return *result;
}
void Send(MessageType t,CoopContainerSnapshotReqMsg out){query=roundTrip(t,out);}
void Send(MessageType t,CoopContainerSnapshotMsg out){response=roundTrip(t,out);}
void Send(MessageType t,CoopContainerChangeMsg out){change=roundTrip(t,out);}
""" + section(coop,"std::unordered_map<uint32_t, int32_t> CollectContents(", "void AddItems(") + \
    section(coop,"struct PendingContainer {", "void OnWorldRefTaken(") + \
    section(coop,"void OnSnapshotRequest(", "// ---------- load-order fingerprint") + r"""
void request(){
    active=&guest;
    RequestContainer(&guest,source,corpse);
    active=&owner;
    OnSnapshotRequest(query);
    active=&guest;
}
void move(int delta){
    guest.number()+=delta;
    CoopContainerChangeMsg m{};
    m.containerFormId=corpse;
    m.ownerId=source;
    m.itemFormId=item.id;
    m.count=delta;
    SendContainerChange(corpse,m);
    assert(!g_pendingSnapshot.contains(corpse));
    active=&owner;
    OnContainerChange(change);
    active=&guest;
}
int main(){
    // Old packets cannot be mistaken for a request/reply with zero-valued new fields.
    inbox.payload.resize(12);assert(!As<CoopContainerSnapshotReqMsg>(inbox));
    inbox.payload.resize(784);assert(!As<CoopContainerSnapshotMsg>(inbox));
    // The current snapshot may fill in missing loot, once.
    owner.number()=1;guest.number()=0;
    request();OnSnapshot(response);assert(guest.number()==1);
    move(-1);OnSnapshot(response);assert(!guest.number() && !owner.number());
    // Old reply after a pickup, then a re-open before that old reply arrives.
    owner.number()=guest.number()=1;
    request();auto old=response;
    move(-1);OnSnapshot(old);assert(!guest.number());
    request();assert(old.requestId!=response.requestId);
    OnSnapshot(old);assert(!guest.number() && g_pendingSnapshot.contains(corpse));
    OnSnapshot(response);assert(!guest.number() && !g_pendingSnapshot.contains(corpse));
    // A deposit must survive the previous empty snapshot as well.
    request();move(1);OnSnapshot(response);assert(guest.number()==1 && owner.number()==1);
    guest.number()=0;request();
    auto other=response;other.requesterId=85;OnSnapshot(other);
    auto wrong=response;wrong.senderId=85;OnSnapshot(wrong);
    assert(guest.number()==0 && g_pendingSnapshot.contains(corpse));
    OnSnapshot(response);assert(guest.number()==1);
    // A transfer from a third client, and a change that predates its event.
    request();auto third=change;third.count=-1;third.senderId=85;
    OnContainerChange(third);assert(!g_pendingSnapshot.contains(corpse));
    OnSnapshot(response);assert(!guest.number());
    request();guest.number()=3;OnSnapshot(response);assert(guest.number()==3);
    request();Authority::elected=85;OnSnapshot(response);assert(guest.number()==3);
    // Dynamic corpses stay bound to the spawning player when area control changes.
    source=87;request();OnSnapshot(response);assert(guest.number()==1);
    guest.number()=0;request();Clock::t+=5s;OnSnapshot(response);assert(!guest.number());
    request();RE::TESObjectREFR replacement{&b};active=&replacement;
    OnSnapshot(response);assert(!guest.number());
    request();auto malformed=response;malformed.count=97;
    OnSnapshot(malformed);assert(!guest.number());
    malformed=response;malformed.entries[0].itemFormId=0;
    OnSnapshot(malformed);assert(!guest.number());
    OnSnapshot(response);assert(!guest.number());
    request();OnSnapshot(response);assert(guest.number()==1);
    // Never clear inventory based on an unloaded list, a living actor or an old activation.
    response={};owner.inventoryList=nullptr;request();assert(!response.requestId);
    owner.inventoryList=&a;owner.number()=0;
    owner.actor.lifeState=RE::ACTOR_LIFE_STATE::kBleedout;
    request();assert(!response.requestId);
    owner.actor.lifeState=RE::ACTOR_LIFE_STATE::kDead;
    request();assert(response.requestId && !response.count);
    guest.actor.lifeState=RE::ACTOR_LIFE_STATE::kAlive;
    OnSnapshot(response);assert(guest.number()==1 && !g_pendingSnapshot.contains(corpse));
    guest.actor.lifeState=RE::ACTOR_LIFE_STATE::kDead;
    request();guest.inventoryList=nullptr;OnSnapshot(response);guest.inventoryList=&b;
    assert(guest.number()==1 && !g_pendingSnapshot.contains(corpse));
    owner.base.kind=guest.base.kind=RE::ENUM_FORM_ID::kCONT;
    request();old=response;request();assert(old.requestId!=response.requestId);
    OnSnapshot(old);assert(guest.number()==1);
    OnSnapshot(response);assert(!guest.number());
    owner.number()=1;
    // Do not advertise the first 96 items as a complete large container.
    RE::TESBoundObject extras[96];
    for(int i=0;i<96;i++) {
        extras[i].id=2000+i;
        a.data.push_back({&extras[i],std::make_shared<RE::Stack>(RE::Stack{1})});
    }
    response={};request();assert(!response.requestId);
    std::puts("Container snapshots passed including relay, legacy packets and inventory changes");
}
"""
run_check(cpp, "container-snapshot-")
