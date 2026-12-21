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
assert "OnNpcEquipment(*m, item.receivedAt);" in source
assert "if (StaleReferenceMessage(item.type, item.receivedAt)) return;" in section(
    "void Dispatch(CoopInboxItem& item)", "void DispatchOne(const CoopInboxItem& item)")
network = (Path(__file__).resolve().parents[1] / "client-ng/src/network/NetworkClient.h").read_text(encoding="utf-8")
enum_start = network.index("enum class MessageType :")
message_type = network[enum_start:network.index("};", enum_start) + 2]
wire = network[network.index("struct CoopModEntry {"):network.index("struct CoopContainerChangeMsg {")]
wire += network[network.index("enum class CompanionPA :"):network.index("struct CoopExplosionMsg {")]

cpp = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <format>
#include <memory>
#include <string>
#include <type_traits>
#include <unordered_set>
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
enum class ENUM_FORM_ID { kWEAP, kARMO };
struct TESAmmo {};
struct TESObjectWEAP {struct InstanceData { TESAmmo* ammo=nullptr; } weaponData;};
using TBO_InstanceData=TESObjectWEAP::InstanceData;
struct TESBoundObject {
    uint32_t id{};
    uint32_t GetFormID() const {return id;}
    ENUM_FORM_ID GetFormType() const {return id==201?ENUM_FORM_ID::kWEAP:ENUM_FORM_ID::kARMO;}
    bool HasKeywordID(uint32_t kw) const {return kw==0x0015503f && id==150;}
    template<class T> T* As(){return nullptr;}
};
using TESObjectARMO=TESBoundObject;
using BGSKeywordForm=TESBoundObject;
struct Stack {
    int count=1;
    bool equipped=false;
    std::shared_ptr<Stack> nextStack;
    bool IsEquipped() const {return equipped;}
};
struct Inventory {
    struct Entry { TESBoundObject* object; std::shared_ptr<Stack> stackData; };
    std::vector<Entry> data;
};
struct BGSObjectInstance {TESBoundObject* obj; TBO_InstanceData* data;};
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
    bool dead=false,disabled=false,deleted=false,loaded=true,mine=false,inFrame=false;
    std::vector<uint32_t> worn{101};
    std::unordered_set<uint32_t> inventory{101};
    bool companion=true;
    uint32_t weapon=0;
    Inventory* inventoryList=nullptr;
    unsigned rebuilds=0,additions=0;
    bool IsDead(bool) const {return dead;}
    bool IsDeleted() const {return deleted;}
    bool IsDisabled() const {return disabled;}
    bool Get3D() const {return loaded;}
    int GetInventoryObjectCount(TESBoundObject* obj){return inventory.contains(obj->id);}
    int GetInventoryObjectCount(TESAmmo*){return 0;}
    void Reset3D(bool,int,bool,int){++rebuilds;}
};
namespace PowerArmor {bool ActorInPowerArmor(Actor& a){return a.inFrame;}}
struct ActorEquipManager {
    static inline unsigned weapons=0,equips=0,removals=0;
    static inline bool ignore=false,fail=false;
    static ActorEquipManager* GetSingleton(){static ActorEquipManager mgr;return &mgr;}
    bool EquipObject(Actor* a,BGSObjectInstance& item,int,int,void*,bool,bool,bool,bool,bool){
        if(item.obj->id==201){++weapons;return true;}
        ++equips;
        if(!ignore && !fail){a->worn.push_back(item.obj->id);std::sort(a->worn.begin(),a->worn.end());}
        return !fail;
    }
    bool UnequipObject(Actor* a,BGSObjectInstance* item,int,void*,int,bool,bool,bool,bool,void*){
        ++removals;
        std::erase(a->worn,item->obj->id);
        return true;
    }
};
}
RE::Actor* current=nullptr;
template<class T> T* LookupForm(uint32_t id){
    if constexpr(std::is_same_v<T,RE::Actor>)return current && id==current->local ? current : nullptr;
    else {static RE::TESBoundObject forms[256];if(!id||id>=256)return nullptr;forms[id].id=id;return &forms[id];}
}
namespace REX {template<class... T> void INFO(T...) {} template<class... T> void WARN(T...) {}}
namespace Authority {bool IOwn(RE::Actor* a){return a->mine;}}
namespace DynamicActors {
    RE::Actor* ResolveNpc(uint32_t,uint32_t){return current;}
    bool IsCompanionKey(uint32_t,uint32_t){return true;}
    bool IsOurCompanion(RE::Actor* a){return a->companion;}
}
constexpr uint32_t kDynamicFormIdStart=0xff000000;
bool IsPowerArmorItem(RE::TESBoundObject* obj){return obj && ((obj->id>=150 && obj->id<=154) || obj->id>=kDynamicFormIdStart);}
void AddItems(RE::Actor* a,RE::TESBoundObject* obj,int){++a->additions;a->inventory.insert(obj->id);}
void AddItems(RE::Actor*,RE::TESAmmo*,int){assert(false);}
void RemoveItems(RE::Actor*,RE::TESBoundObject*,int){assert(false);}
#pragma pack(push,1)
""" + wire + r"""
#pragma pack(pop)
static_assert(offsetof(CoopNpcEquipmentMsg,companionPA)==10 && offsetof(CoopNpcEquipmentMsg,forms)==12);
static_assert(offsetof(CoopNpcEquipmentMsg,weaponFormId)==108 && offsetof(CoopNpcEquipmentMsg,weaponMods)==112);
static_assert(CoopNpcEquipmentMsg{}.companionPA==CompanionPA::unknown);
CoopNpcEquipmentMsg baseline(){
    CoopNpcEquipmentMsg msg{};
    msg.senderId=5;msg.npcFormId=71;msg.count=1;msg.forms[0]=101;
    return msg;
}
""" + section("struct NpcOwner {", "// Keeps bodies alive") + section("struct Worn\n", "bool IsWeapon(") + \
    section("std::vector<uint32_t> ModKey(", "std::vector<uint32_t> g_lastSentEquip") + r"""
struct WantMods {uint32_t weapon; uint8_t count; CoopModEntry mods[kMaxItemMods];};
void GiveModdedWeapon(RE::Actor*,RE::TESBoundObject*,const WantMods&){assert(false);}
RE::TBO_InstanceData* StackInstance(RE::Actor*,RE::TESBoundObject*,uint32_t&){return nullptr;}
static int reads=0;
Worn ReadWorn(RE::Actor* a){++reads;return {a->worn,a->weapon};}
""" + section("Worn ReadOwnedNpcWorn(", "// Owner side, once a second") + \
    section("void OnNpcEquipment(", "// ---------- items ----------") + \
    section("bool TakeNpcRedraw(", "void ApplyNpcHealth(") + message_type + \
    section("bool StaleReferenceMessage(", "void Dispatch(CoopInboxItem& item)") + r"""
void receive(const CoopNpcEquipmentMsg& msg,Clock::time_point at){
    if (!StaleReferenceMessage(MessageType::CoopNpcEquipment,at)) OnNpcEquipment(msg,at);
}
CoopNpcEquipmentMsg sentPacket{};
bool send(RE::Actor* a){
    auto now=Clock::now();
    do {
""" + section("const Worn w = ReadOwnedNpcWorn(a);", "Send(MessageType::CoopNpcEquipment, msg);") + r"""
        sentPacket=msg;
        return true;
    } while(false);
    return false;
}
int apply(){
    const int before=reads;
    ApplyNpcEquipment();
    return reads-before;
}

void testClothing(){
    using M=RE::ActorEquipManager;
    RE::Actor a{0xff0024ef,8};
    current=&a;
    auto packet=baseline();
    auto tick=[&](auto dt){
        Clock::t+=dt;
        TrackNpcOwner(&a,5,71);
        return apply();
    };
    auto request=[&](uint32_t item){
        packet.forms[0]=item;
        receive(packet,Clock::now());
    };
    ResetReferenceCaches();
    g_npcOwners.clear();
    M::equips=M::weapons=M::removals=0;
    // Equip reports success before the model actually acquires the item.
    M::ignore=true;
    request(102);
    assert(tick(0ms)==1 && M::equips==1 && a.rebuilds==1 && a.additions==1);
    request(102);
    assert(!tick(1499ms) && a.worn==std::vector<uint32_t>{101});
    M::ignore=false;
    assert(tick(1ms)==1 && M::equips==2 && a.additions==1 && M::removals==0);
    assert(tick(1500ms)==1 && M::removals==1 && a.rebuilds==3);
    assert(tick(1500ms)==1 && !g_npcWornApplied.at(a.local).pending);
    assert(a.worn==std::vector<uint32_t>{102} && !TakeNpcRedraw(a.local));

    // Frames and incomplete lists cannot strip or replace a companion's clothes.
    const auto resets=a.rebuilds;
    for(unsigned form:{150u,999u,0u}){
        packet.count=form?1:0;request(form);
        assert(tick(1ms)==1 && a.rebuilds==resets && a.additions==1);
    }
    packet.count=2;packet.forms[1]=150;request(103);
    assert(tick(1ms)==1 && a.rebuilds==resets && a.additions==1);
    packet.count=1;
    a.inFrame=true;request(103);
    assert(tick(1ms)==1 && a.rebuilds==resets && a.additions==1);
    a.inFrame=false;

    // A failed operation gets two bounded retries. The weapon is applied only once.
    M::fail=true;
    packet.weaponFormId=201;packet.forms[1]=201;packet.count=2;
    request(104);
    const auto prior=M::equips;
    assert(tick(1ms)==1 && M::weapons==1 && a.rebuilds==resets+1);
    for(int i=0;i<8;++i){request(104);tick(1500ms);}
    assert(M::equips==prior+3 && M::weapons==1 && a.rebuilds==resets+1);
    assert(a.worn==std::vector<uint32_t>{102});
    M::fail=false;
    // New snapshot with clothing only, then loss on a later 3D reload.
    packet.weaponFormId=0;packet.count=1;
    request(102);assert(tick(1ms)==1);
    a.worn.clear();
    assert(tick(9999ms)==0);
    request(102);assert(tick(1ms)==1 && a.worn==std::vector<uint32_t>{102});
    a.inventory.erase(102);a.worn.clear();
    const auto grants=a.additions;
    assert(tick(1500ms)==1 && a.additions==grants && a.worn.empty());

    // Stale packets and dead, hidden, local or no-longer-bound actors cannot be dressed.
    request(105);assert(!tick(15001ms));request(105);
    for(bool* flag:{&a.disabled,&a.deleted,&a.dead,&a.mine}){*flag=true;assert(!tick(1ms));*flag=false;}
    a.loaded=false;assert(!tick(1ms));a.loaded=true;
    Clock::t+=2001ms;assert(!apply());
    assert(a.additions==grants && tick(0ms)==1 && a.worn==std::vector<uint32_t>{105});
    ReleaseNpcMirror(a.local);
    assert(!tick(2s));
}

void testCompanionPA(){
    using M=RE::ActorEquipManager;
    ResetReferenceCaches();
    g_npcOwners.clear();
    M::equips=M::weapons=M::removals=0;
    RE::Actor owner{71,14}, mirror{0xff001092,15};
    current=&mirror;
    auto update=[&](CoopNpcEquipmentMsg msg){
        msg.senderId=5;
        TrackNpcOwner(&mirror,5,71);
        receive(msg,Clock::now());
        assert(apply()==1);
        return g_npcWornWant.at(NpcEquipmentKey(5,71));
    };
    // The very same frame ARMO can be present before and after entry.
    owner.worn={150};
    assert(send(&owner) && sentPacket.companionPA==CompanionPA::onFoot && !send(&owner));
    assert(DescribeCompanionPA(update(sentPacket))=="on-foot frames=1 otherPA=0");
    owner.inFrame=true;
    assert(send(&owner) && sentPacket.companionPA==CompanionPA::inFrame && !send(&owner));
    assert(DescribeCompanionPA(update(sentPacket))=="in-frame frames=1 otherPA=0");

    // No ordinary undersuit or loose, depleted, local-only or duplicate PA items.
    auto equipped=std::make_shared<RE::Stack>(1,true);
    auto carried=std::make_shared<RE::Stack>(1,false);
    RE::TESBoundObject runtime{kDynamicFormIdStart+1};
    RE::Inventory inv;
    inv.data={{LookupForm<RE::TESBoundObject>(150),equipped},
              {LookupForm<RE::TESBoundObject>(151),std::make_shared<RE::Stack>(1,false,equipped)},
              {LookupForm<RE::TESBoundObject>(152),carried},
              {LookupForm<RE::TESBoundObject>(153),std::make_shared<RE::Stack>(0,true)},
              {LookupForm<RE::TESBoundObject>(154),nullptr},
              {LookupForm<RE::TESBoundObject>(102),equipped},
              {&runtime,equipped},{nullptr,nullptr}};
    owner.inventoryList=&inv;
    owner.worn={102,150,201};
    owner.weapon=201;
    assert(send(&owner) && sentPacket.weaponFormId==201 && sentPacket.count==3);
    auto want=update(sentPacket);
    assert((want.forms==std::vector<uint32_t>{150,151,201}));
    assert(DescribeCompanionPA(want)=="in-frame frames=1 otherPA=1");
    assert(M::weapons==1 && mirror.additions==1 && mirror.inventory.contains(201));
    owner.worn={102};
    owner.weapon=0;
    owner.inventoryList=nullptr;
    assert(send(&owner) && sentPacket.count==0);
    assert(DescribeCompanionPA(update(sentPacket))=="in-frame frames=0 otherPA=0");

    // Even a mixed-version or partial list containing only a normal outfit cannot
    // replace the mirror's clothes in PA. Once on foot it becomes actionable.
    auto packet=baseline();
    packet.forms[0]=102;
    packet.companionPA=CompanionPA::inFrame;
    update(packet);
    assert(M::equips==0 && M::removals==0 && mirror.additions==1 && mirror.worn==std::vector<uint32_t>{101});
    packet.companionPA=CompanionPA::onFoot;
    update(packet);
    assert(M::equips==1 && mirror.inventory.contains(102) && M::removals==0);
    packet.forms[0]=150;
    packet.companionPA=static_cast<CompanionPA>(255);
    assert(update(packet).companionPA==CompanionPA::unknown && M::equips==1 && M::removals==0);
    owner.companion=false;
    owner.inventoryList=&inv;
    assert(send(&owner) && sentPacket.companionPA==CompanionPA::unknown && sentPacket.count==1 && sentPacket.forms[0]==102);
    ReleaseNpcMirror(mirror.local);
}

void testArmorAndWeaponChanges(){
    using M=RE::ActorEquipManager;
    ResetReferenceCaches();
    g_npcOwners.clear();
    M::equips=M::weapons=M::removals=0;
    RE::Actor a{0xff0024ee,9};
    current=&a;
    auto packet=baseline();
    auto update=[&](auto dt){
        Clock::t+=dt;
        TrackNpcOwner(&a,5,71);
        receive(packet,Clock::now());
        apply();
    };

    // A normal snapshot arrives while this actor is still in a frame. Once the
    // frame is gone the very same snapshot needs its first inventory grant.
    a.inFrame=true;
    packet.forms[0]=102;
    update(0ms);
    for(int i=0;i<4;++i) update(1500ms);
    assert(a.additions==0 && M::equips==0 && M::removals==0);
    a.inFrame=false;
    update(10s);
    assert(a.additions==1 && M::equips==1 && a.inventory.contains(102));
    update(1500ms);
    update(1500ms);
    assert(a.worn==std::vector<uint32_t>{102});

    // A traded-away coat does not reappear when only the gun changes, even
    // after the armor check settles or a PA snapshot interrupts the stream.
    a.inventory.erase(102);a.worn.clear();
    packet.weaponFormId=201;packet.forms[1]=201;packet.count=2;
    update(10s);
    assert(!a.inventory.contains(102) && M::weapons==1 && a.inventory.contains(201));
    const auto grants=a.additions;
    packet.numWeaponMods=1;packet.weaponMods[0].modFormId=13;
    update(1500ms);  // the mock rejects removing or cloning an existing gun
    packet.weaponMods[0].modFormId=14;
    update(1500ms);
    update(1500ms);
    assert(!a.inventory.contains(102) && a.additions==grants);
    assert(g_npcWornApplied.at(a.local).repairs==2);
    packet.forms[0]=150;update(1ms);
    packet.forms[0]=102;update(1ms);
    assert(!a.inventory.contains(102) && a.additions==grants);

    // Mod changes cannot replace a traded gun. A new accessory may still be
    // equipped, without granting either traded item a second time.
    a.inventory.erase(201);
    packet.weaponMods[0].modFormId=15;
    update(1ms);
    assert(!a.inventory.contains(201) && a.additions==grants);
    packet.forms[2]=103;packet.count=3;
    update(1ms);
    assert(!a.inventory.contains(201) && a.additions==grants+1);
    assert(a.worn==std::vector<uint32_t>{103});
    ReleaseNpcMirror(a.local);
}
int main(){
    constexpr uint32_t id=0xff001970;
    RE::Actor original{id,1}, replacement{id,2};
    current=&original;
    auto packet=baseline();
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
                     MessageType::CoopQuestStage,MessageType::CoopQuestSnapshotReq,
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
    testClothing();
    testArmorAndWeaponChanges();
    testCompanionPA();
    std::puts("Companion PA passed: legacy layout, frame vs occupancy, equipped stacks and local clothes");
    std::puts("NPC armor passed: deferred first application, trades and weapon-only changes");
    std::puts("NPC clothing verification, bounded retries and PA preservation passed");
    std::puts("NPC gear passed: source handoff, release, reused IDs, resend, redraw, reset and queued snapshots");
}
"""
run_check(cpp, "npc-gear-")
