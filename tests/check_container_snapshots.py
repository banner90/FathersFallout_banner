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
assert "if (g_settings.items) ReceiveContainerChange(item);" in coop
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
#include <deque>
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
""" + section(wire, "struct CoopModEntry {", "struct CoopEquipmentMsg {") + \
    section(wire, "struct CoopContainerSnapshotReqMsg {", "struct CoopQuestStageMsg {") + r"""
#pragma pack(pop)
static_assert(sizeof(CoopContainerChangeMsg)==216 && offsetof(CoopContainerPickupMsg,requestId)==216);
static_assert(sizeof(CoopContainerPickupMsg)==220 && offsetof(CoopContainerPickupMsg,change)==0);
static_assert(offsetof(CoopContainerSnapshotReqMsg,requestId)==12 && sizeof(CoopContainerSnapshotReqMsg)==16);
static_assert(offsetof(CoopContainerSnapshotMsg,requesterId)==784 && sizeof(CoopContainerSnapshotMsg)==792);
constexpr uint32_t corpse = 0x61ad2;
constexpr uint32_t kDynamicFormIdStart = 0xFF000000;
enum class MessageType { CoopContainerChange, CoopContainerSnapshotReq, CoopContainerSnapshot };
namespace RE {
enum class ENUM_FORM_ID {kCONT, kNPC, kFURN};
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
    bool loaded=true, disabled=false, hidden=false;
    Base* GetObjectReference(){return &base;}
    template<class T> T* As(){return base.kind==ENUM_FORM_ID::kNPC?&actor:nullptr;}
    uint32_t GetFormID() const {return corpse;}
    bool Get3D() const {return loaded;}
    bool IsDisabled() const {return disabled;}
    void Disable(){disabled=true;}
    bool IsDeleted() const {return false;}
    int GetPosition() const {return 0;}
    ObjectRefHandle GetHandle(){return {this};}
    int32_t& number(size_t i=0){return inventoryList->data.at(i).stackData->count;}
    int32_t& stack(TESBoundObject* obj){
        for(auto& slot:inventoryList->data) if(slot.object==obj) return slot.stackData->count;
        std::abort();
    }
    int32_t GetInventoryObjectCount(TESBoundObject* obj){return inventoryList ? stack(obj) : 0;}
};
}
RE::TESBoundObject item{0x366c5},cola{0x4835d},food{0x330fa};
RE::Inventory a{{{&item,std::make_shared<RE::Stack>()}}}, b{{{&item,std::make_shared<RE::Stack>()}}};
RE::TESObjectREFR owner{&a},guest{&b},*active=&guest;
uint32_t source=0;
RE::TESObjectREFR* ResolveRef(uint32_t o,uint32_t ref){return o==source && ref==corpse?active:nullptr;}
template <class T> T* LookupForm(uint32_t f){
    for(auto* obj:{&item,&cola,&food}) if(obj->id==f) return obj;
    return nullptr;
}
template <> RE::TESObjectREFR* LookupForm<RE::TESObjectREFR>(uint32_t f){
    return f==corpse?active:nullptr;
}
namespace Activity {
    RE::TESObjectREFR* busy=nullptr;
    bool IsPowerArmorFrame(RE::TESObjectREFR* ref){return ref->base.kind==RE::ENUM_FORM_ID::kFURN;}
    bool LocalPlayerUsingFrame(RE::TESObjectREFR* ref){return IsPowerArmorFrame(ref) && ref==busy;}
}
bool IsHost(){return active==&owner;}
namespace Workshop {void HideRef(RE::TESObjectREFR* ref){ref->hidden=true;}}
namespace Authority {
    uint32_t elected=87;
    uint32_t host=87;
    uint32_t HostId(){return host;}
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
bool refuseRemoval=false;
void RemoveItems(RE::TESObjectREFR* dest,RE::TESBoundObject* obj,int n){if(!refuseRemoval)dest->stack(obj)-=n;}
void AddItems(RE::TESObjectREFR* dest,RE::TESBoundObject* obj,int n){dest->stack(obj)+=n;}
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
    uint32_t sender=0;
    assert(result && inbox.type==type);
    std::memcpy(&sender,inbox.payload.data(),sizeof(sender));
    assert(sender==Authority::MyId());
    return *result;
}
void Send(MessageType t,CoopContainerSnapshotReqMsg out){query=roundTrip(t,out);}
void Send(MessageType t,CoopContainerSnapshotMsg out){response=roundTrip(t,out);}
void Send(MessageType t,CoopContainerChangeMsg out){change=roundTrip(t,out);}
void Send(MessageType t,CoopContainerPickupMsg out){change=roundTrip(t,out).change;}
""" + section(coop,"std::unordered_map<uint32_t, int32_t> CollectContents(", "void AddItems(") + \
    section(coop,"struct PendingContainer {", "// ---------- load-order fingerprint") + r"""
void request(){
    active=&guest;
    query={};
    RequestContainer(&guest,source,corpse);
    active=&owner;
    OnSnapshotRequest(query);
    active=&guest;
}
void move(int delta, bool expectPickup=false){
    guest.number()+=delta;
    CoopContainerChangeMsg m{};
    m.containerFormId=corpse;
    m.ownerId=source;
    m.itemFormId=item.id;
    m.count=delta;
    SendContainerChange(corpse,m);
    const auto packet=inbox;
    assert(As<CoopContainerChangeMsg>(packet)->count==delta); // unchanged prefix for 0.30.8
    assert(bool(As<CoopContainerPickupMsg>(packet))==expectPickup);
    assert(g_pendingSnapshot.contains(corpse)==expectPickup);
    // The two processes have independent maps. Receiving a change on the host
    // must not erase the guest's new request in this single-process fixture.
    decltype(g_pendingSnapshot) waiting;
    waiting.swap(g_pendingSnapshot);
    active=&owner;
    ReceiveContainerChange(packet);
    active=&guest;
    waiting.swap(g_pendingSnapshot);
}
void testFrameTransfers(){
    owner.base.kind=guest.base.kind=RE::ENUM_FORM_ID::kFURN;
    owner.number()=guest.number()=1;
    Activity::busy=&owner;
    assert(!IsLootTarget(&owner) && !IsStaticBox(&owner,0,corpse));
    // A legacy withdrawal, a deposit and an extended pickup must all leave a busy frame alone.
    move(-1);assert(owner.number()==1);
    move(1);assert(owner.number()==1);
    auto transfer=change;
    transfer.numMods=1;
    active=&owner;
    OnContainerChange(transfer);  // AddModdedItem aborts if called
    active=&guest;
    transfer.numMods=0;
    transfer.count=-1;
    roundTrip(MessageType::CoopContainerChange,CoopContainerPickupMsg{transfer,123});
    active=&owner;
    ReceiveContainerChange(inbox);
    assert(owner.number()==1 && !g_stats.applied && !g_stats.containerOps && !response.requestId);

    // Another frame is in use. Manual transfers on the free one still work.
    Activity::busy=&guest;
    active=&guest;
    move(-1);assert(!owner.number() && !guest.number());
    move(1);assert(owner.number()==1 && guest.number()==1 && g_stats.containerOps==2);
    Activity::busy=nullptr;
    for(auto* ref:{&owner,&guest}){
        active=ref;
        OnWorldRefTaken({85,corpse});
        assert(!ref->hidden && !ref->disabled);
        ref->base.kind=RE::ENUM_FORM_ID::kNPC;
        OnWorldRefTaken({85,corpse});
        assert(ref->disabled==IsHost() && ref->hidden!=IsHost());
        ref->disabled=ref->hidden=false;
    }
    assert(g_stats.applied==4);
}
int main(){
    testFrameTransfers();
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
    // Static exploration box. In this fixture the guest rolled one Jet, the host
    // rolled three. The guest takes one before the opening snapshot arrives.
    source=0;Authority::elected=Authority::host;
    for(auto* inventory:{&a,&b}) for(auto* obj:{&cola,&food})
        inventory->data.push_back({obj,std::make_shared<RE::Stack>()});
    owner.number()=3;guest.number()=1;guest.number(1)=2;guest.number(2)=1;
    request();old=response;
    move(-1,true);
    assert(old.requestId!=response.requestId && response.requesterId==89);
    OnSnapshot(old);assert(!guest.number() && g_pendingSnapshot.contains(corpse));
    OnSnapshot(response);
    if (guest.number()!=2 || owner.number()!=2) {
        std::printf("Fast pickup diverged: host=%d guest=%d\n",owner.number(),guest.number());
        return 1;
    }
    assert(CollectContents(&guest)==CollectContents(&owner));
    assert(!guest.number(1) && !guest.number(2));
    // An inventory event for the second stack hasn't arrived yet.
    guest.number(1)=2;request();guest.number(1)=0;
    move(-1);OnSnapshot(response);assert(guest.number()==1 && !guest.number(1));
    // The host may also have other unclaimed stacks missing on this peer.
    owner.number(1)=2;request();move(-1,true);OnSnapshot(response);
    assert(!guest.number() && guest.number(1)==2);guest.number(1)=owner.number(1)=0;
    // The second transfer invalidates the first receipt. No resurrected last item.
    owner.number()=guest.number()=2;
    request();move(-1,true);auto first=response;
    request();assert(!query.requestId); // reactivation must not discard the first receipt
    move(-1,true);assert(first.requestId!=response.requestId && response.count==0);
    OnSnapshot(first);assert(!guest.number());OnSnapshot(response);
    assert(!guest.number() && !owner.number() && g_pendingSnapshot.empty());
    // A successful second debit cannot acknowledge a failed first debit.
    guest.number()=owner.number()=2;
    request();refuseRemoval=true;move(-1,true);refuseRemoval=false;
    move(-1,true);OnSnapshot(response);assert(!guest.number() && owner.number()==1);
    g_pendingSnapshot.clear();
    // A delayed pickup receipt cannot undo a deposit or another player's change.
    owner.number()=guest.number()=1;
    request();move(-1,true);first=response;move(1);OnSnapshot(first);
    assert(guest.number()==1 && owner.number()==1);
    request();move(-1,true);first=response;third.count=1;OnContainerChange(third);
    OnSnapshot(first);assert(guest.number()==1 && g_pendingSnapshot.empty());
    // Unresolved, partial and refused removals cannot be acknowledged as successful.
    owner.number()=1;guest.number()=2;
    request();response={};move(-2,true);assert(!response.requestId);
    Clock::t+=5s;
    owner.number()=guest.number()=1;
    request();response={};refuseRemoval=true;move(-1,true);refuseRemoval=false;
    assert(!response.requestId && owner.number()==1 && !guest.number());
    request();assert(!query.requestId && !response.requestId && !guest.number());
    Clock::t+=5s;
    guest.number()=1;request();response={};owner.inventoryList=nullptr;
    move(-1,true);assert(!response.requestId);owner.inventoryList=&a;
    Clock::t+=5s;
    // A changed host, unloaded reference, save or expired request cannot apply the reply.
    owner.number()=3;guest.number()=1;
    request();move(-1,true);Authority::host=88;OnSnapshot(response);Authority::host=87;
    assert(!guest.number());
    guest.number()=1;request();move(-1,true);guest.loaded=false;OnSnapshot(response);
    assert(!guest.number());guest.loaded=true;
    owner.number()=3;guest.number()=1;
    request();move(-1,true);g_pendingSnapshot.clear();OnSnapshot(response);assert(!guest.number());
    guest.number()=1;request();Clock::t+=5s;move(-1);OnSnapshot(response);assert(!guest.number());
    // No automatic corrections for built boxes or if the host is not in control.
    owner.number()=guest.number()=1;source=87;
    request();move(-1);OnSnapshot(response);assert(!guest.number());source=0;
    owner.number()=guest.number()=1;request();Authority::elected=85;
    move(-1);OnSnapshot(response);assert(!guest.number());Authority::elected=87;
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
