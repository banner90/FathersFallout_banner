"""Exercise the real delayed drop checks with world refs, inventory removals and a controllable clock."""
from msvc_check import root, run_check

src = root / "client-ng/src"
coop = (src / "sync/CoopSync.cpp").read_text(encoding="utf-8")
wire = (src / "network/NetworkClient.h").read_text(encoding="utf-8")


def section(text, first, last):
    start = text.index(first)
    return text[start:text.index(last, start)]


sink = section(coop, "class ContainerSink final", "class ActivateSink final")
assert "QueueDrop(" in sink and "CoopItemDropped" not in sink and "CancelPendingDrop(" in sink
assert "CancelPendingDrop(" in section(coop, "class ActivateSink final", "class HitSink final")
tick = section(coop, "void Tick()", "static void ResetBodyEquipment()\n    {")
assert "CheckPendingDrops(" in tick and "ClearPendingDrops();" in tick
assert tick.index("net.DrainCoopInbox()") < tick.index("PlaceNearbyDrops(session)")
assert "g_incomingDrops.clear()" in tick and "OnItemDropped(*m, item.receivedAt)" in coop
stale = section(coop, "bool StaleReferenceMessage(", "void Dispatch(CoopInboxItem&")
assert "CoopItemDropped" in stale and "CoopDropTaken" in stale
receive = section(coop, "void OnItemDropped(", "class ContainerSink final")
for forbidden in ("AddItems(", "RemoveItem(", "GetBodies(", "AddObjectToContainer("):
    assert forbidden not in receive
for first, last in (("void OnGameLoaded()", "void OnDisconnected()"),
                    ("void OnDisconnected()", "bool GetPlayerVitals(")):
    assert "ResetDrops();" in section(coop, first, last)

cpp = r"""
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <limits>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using namespace std::chrono_literals;
struct Clock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{100s};
    static time_point now(){return t;}
};
namespace REX {
    template<class... T> void INFO(T...) {}
    template<class... T> void WARN(T...) {}
}
#pragma pack(push, 1)
""" + section(wire, "struct CoopModEntry {", "struct CoopContainerChangeMsg {") + \
    section(wire, "struct CoopItemDroppedMsg {", "enum class CompanionPA") + \
    section(wire, "struct CoopDropTakenMsg {", "// Workshop objects") + r"""
#pragma pack(pop)
constexpr uint32_t kPlayerRefId=0x14, kDynamicFormIdStart=0xff000000, fort=0xbb078;
constexpr uint32_t refId=0xff00135f, itemId=0xb1db9;
namespace RE {
struct TESContainerChangedEvent {
    uint32_t oldContainerFormID=kPlayerRefId, newContainerFormID=0, baseObjectFormID=itemId;
    int32_t itemCount=1;
    uint32_t referenceFormID=refId;
    uint16_t uniqueID=0;
};
struct NiPoint3 {
    float x=1, y=2, z=3;
    float GetSquaredDistance(NiPoint3 p) const {
        return (x-p.x)*(x-p.x)+(y-p.y)*(y-p.y)+(z-p.z)*(z-p.z);
    }
    float GetDistance(NiPoint3 p) const {return std::sqrt(GetSquaredDistance(p));}
};
enum class ENUM_FORM_ID {kWEAP,kARMO,kAMMO,kALCH,kMISC,kBOOK,kKEYM,kNOTE,kINGR,kSLGM,kNPC_};
struct TESBoundObject {
    ENUM_FORM_ID type=ENUM_FORM_ID::kWEAP;
    auto GetFormType() const{return type;}
    uint32_t id=itemId;
    uint32_t GetFormID() const {return id;}
};
struct TESObjectREFR;
namespace BSContainer {enum class ForEachResult {kStop,kContinue};}
struct TESObjectCELL {
    TESObjectREFR* member=nullptr;
    bool attached=true, interior=true;
    int* worldSpace=nullptr;
    bool IsInterior() const{return interior;}
    bool IsAttached() const {return attached;}
    template<class F> void ForEachReference(F visit){if(member) visit(member);}
} cell;
struct ObjectRefHandle {
    TESObjectREFR* p=nullptr;
    auto get() const{return std::shared_ptr<TESObjectREFR>(std::shared_ptr<TESObjectREFR>(),p);}
    explicit operator bool() const {return p!=nullptr;}
    bool operator==(const ObjectRefHandle&) const=default;
};
struct Extra {
    int mod=0xabcd, count=1;
    void SetCount(int16_t n){count=n;}
};
struct TESObjectREFR {
    uint32_t id=refId, space=fort;
    TESBoundObject base{};
    TESObjectCELL* parent=&cell;
    bool loaded=true, deleted=false, disabled=false;
    NiPoint3 pos{};
    std::shared_ptr<Extra> extraList=std::make_shared<Extra>();
    void Disable(){disabled=true;}
    void SetDelete(bool b){deleted=b;}
    uint32_t GetFormID() const {return id;}
    TESBoundObject* GetObjectReference(){return &base;}
    TESObjectCELL* GetParentCell() const {return parent;}
    bool IsDeleted(){return deleted;}
    bool IsDisabled(){return disabled;}
    bool Get3D() const {return loaded;}
    NiPoint3 GetPosition() const {return pos;}
    ObjectRefHandle GetHandle(){return {this};}
} drop, other, *resolved=nullptr;
struct NEW_REFR_DATA {
    TESBoundObject* object=nullptr;
    NiPoint3 location, direction;
    TESObjectCELL* interior=nullptr;
    int* world=nullptr;
};
TESBoundObject item;
struct TESDataHandler {
    static TESDataHandler* GetSingleton(){ static TESDataHandler d; return &d; }
    int creates=0;
    bool fail=false;
    ObjectRefHandle CreateReferenceAtLocation(const NEW_REFR_DATA& data) {
        assert(data.object==&item);
        assert(cell.interior ? data.interior==&cell && !data.world : !data.interior && data.world==cell.worldSpace);
        if(fail)return {};
        ++creates;
        drop=TESObjectREFR{};
        drop.pos=data.location;
        resolved=&drop;
        return drop.GetHandle();
    }
};
struct PlayerCharacter:TESObjectREFR {
    static PlayerCharacter* GetSingleton(){static PlayerCharacter player;return &player;}
};
}
namespace Authority {
    uint32_t SpaceOf(const RE::TESObjectREFR* ref){return ref && ref->parent?ref->space:0;}
    uint32_t LocalSpace(){return SpaceOf(RE::PlayerCharacter::GetSingleton());}
    uint32_t LocalSpaceAtomic(){return LocalSpace();}
}
template<class T> T* LookupForm(uint32_t fid){
    if constexpr(std::is_same_v<T,RE::TESBoundObject>)return RE::item.id==fid?&RE::item:nullptr;
    else return RE::resolved && RE::resolved->id==fid?RE::resolved:nullptr;
}
struct {unsigned applied=0;} g_stats;
namespace Range {float BodySpawn(){return 7000;}}
namespace Explosions {bool busy=false; bool Transitioning(){return busy;}}
void ApplyMods(RE::TESObjectREFR* r,const CoopModEntry* mods,uint8_t n){
    assert(r==&RE::drop);
    if(n)r->extraList->mod=mods[0].modFormId;
}
uint8_t ReadMods(const RE::Extra* extra,CoopModEntry* out){
    if(!extra)return 0;
    out[0]={uint32_t(extra->mod),3,2,{}};
    return 1;
}
struct NetworkClient {
    uint64_t session=1;
    uint32_t GetPlayerId()const{return 183;}
    static NetworkClient& GetInstance(){static NetworkClient net;return net;}
    uint64_t ActiveSession() const {return session;}
};
enum class MessageType {CoopItemDropped};
std::vector<CoopItemDroppedMsg> sent;
void Send(MessageType kind,const CoopItemDroppedMsg& msg){
    assert(kind==MessageType::CoopItemDropped);
    sent.push_back(msg);
}
""" + section(coop, "struct DropKey {", "class ContainerSink final") + r"""

using namespace RE;
constexpr uint64_t session=1;
void setup(){
    ResetDrops();
    sent.clear();
    NetworkClient::GetInstance().session=session;
    drop=TESObjectREFR{};
    drop.pos={44,55,66};
    cell={&drop,true};
    resolved=&drop;
    PlayerCharacter::GetSingleton()->space=fort;
}
void tick(int times=1,uint64_t s=session){
    for(int i=0;i<times;++i){ Clock::t+=100ms; CheckPendingDrops(s); }
}
void reject(){
    QueueDrop({},session);
    tick(21);
    assert(sent.empty() && g_pendingDrops.empty() && g_myDrops.empty());
}
int main(){
    // BoSM01 replay produced these same four events on two joins. Deletion may
    // leave a temporary inventory ref with the right base ID but no world entry.
    for(int join=0;join<2;++join){
        for(auto e: {TESContainerChangedEvent{kPlayerRefId,0,0xb1db9,1,0xff00135f},
                     TESContainerChangedEvent{kPlayerRefId,0,0xb1dbd,1,0xff0013b0},
                     TESContainerChangedEvent{kPlayerRefId,0,0xb1db8,1,0xff001320},
                     TESContainerChangedEvent{kPlayerRefId,0,0xb1dbc,1,0xff001359}}){
            setup();
            drop.id=e.referenceFormID;
            drop.base.id=e.baseObjectFormID;
            cell.member=&other;
            QueueDrop(e,session);
            tick();
            drop.deleted=true;
            tick(2);
            assert(sent.empty() && g_myDrops.empty());
        }
    }
    setup(); resolved=nullptr; reject(); // no fallback to player coordinates
    setup(); drop.base.id++; reject();
    setup(); drop.disabled=true; reject();
    setup(); drop.deleted=true; reject();
    setup(); drop.loaded=false; reject();
    setup(); drop.parent=nullptr; reject();
    setup(); cell.attached=false; reject();
    setup(); cell.member=&other; reject();
    setup(); drop.space++; reject();
    setup(); drop.pos.x=4000; reject();
    setup(); drop.pos.y=std::numeric_limits<float>::quiet_NaN(); reject();
    setup(); QueueDrop({},session); tick(); PlayerCharacter::GetSingleton()->space++; tick(3);
    assert(sent.empty());
    setup(); QueueDrop({},session); tick(); CancelPendingDrop(refId); tick(3);
    assert(sent.empty());
    setup(); QueueDrop({},session); tick(); ClearPendingDrops(); tick(3);
    assert(sent.empty());
    setup(); QueueDrop({},session); tick(); ResetDrops(); tick(3);
    assert(sent.empty());
    setup(); QueueDrop({},session); tick(); NetworkClient::GetInstance().session=2; tick(3,2);
    assert(sent.empty() && g_pendingDrops.empty());
    setup(); QueueDrop({},session); tick(); NetworkClient::GetInstance().session=2; tick(3);
    assert(sent.empty() && g_myDrops.empty());

    // Even if 3D has not attached yet, an ID reused for the same base must fail.
    for(bool loaded: {true,false}){
        setup(); drop.loaded=loaded;
        QueueDrop({},session); tick();
        resolved=cell.member=&other;
        tick(3);
        assert(sent.empty() && g_pendingDrops.empty());
    }
    // Intermittent 3D resets the two-tick observation. A duplicate notification
    // before or after the send must not duplicate the item or lose stack mods.
    setup();
    TESContainerChangedEvent e{};
    e.itemCount=3;
    QueueDrop(e,session); tick();
    drop.loaded=false; tick();
    drop.loaded=true; tick();
    assert(sent.empty());
    QueueDrop(e,session); tick();
    QueueDrop(e,session); tick(3);
    assert(sent.size()==1 && g_myDrops.at(refId).get().get()==&drop);
    const auto& m=sent.front();
    assert(m.refFormId==refId && m.itemFormId==itemId && m.count==3 && m.space==fort);
    assert(m.x==44 && m.y==55 && m.z==66 && m.numMods==1);
    assert(m.mods[0].modFormId==0xabcd && m.mods[0].index==3 && m.mods[0].rank==2);
    ResetDrops();
    assert(g_myDrops.empty());
    QueueDrop(e,session); tick(2);
    assert(sent.size()==2);
    // 20:29:26 and 21:07:13: peer 182 absent, same base as our equipped
    // rifle, then dozens of clothes after a 30 s load. No inventory APIs
    // exist in this fixture, including on the player.
    auto& dh=*TESDataHandler::GetSingleton();
    auto* player=PlayerCharacter::GetSingleton();
    setup();
    auto copy=sent.front();
    copy.senderId=182;
    copy.itemFormId=item.id=player->base.id=0x24f55;
    copy.mods[0].modFormId=0x1234;
    copy.x=8000;
    OnItemDropped(copy,Clock::now());
    PlaceNearbyDrops(session);
    assert(!dh.creates && g_incomingDrops.size()==1);
    CoopDropTakenMsg taken{182,182,copy.refFormId};
    OnDropTaken(taken);
    player->pos.x=8000;
    PlaceNearbyDrops(session);
    assert(!dh.creates && g_incomingDrops.empty());
    OnItemDropped(copy,Clock::now());
    OnItemDropped(copy,Clock::now());
    Explosions::busy=true;
    PlaceNearbyDrops(session);
    assert(!dh.creates && g_incomingDrops.size()==1);
    Explosions::busy=false;
    PlaceNearbyDrops(session);
    assert(dh.creates==1 && drop.pos.x==8000 && drop.extraList->count==3 && drop.extraList->mod==0x1234);
    assert(player->extraList->count==1 && player->extraList->mod==0xabcd);
    OnItemDropped(copy,Clock::now());
    PlaceNearbyDrops(session);
    assert(dh.creates==1 && g_dropCopies.size()==1);
    resolved=&other; // engine reused the ID; late pickup must not delete the new ref
    OnDropTaken(taken);
    assert(!other.deleted && g_dropCopies.empty() && g_dropByLocalRef.empty());
    int world=1; cell.interior=false;cell.worldSpace=&world;
    copy.itemFormId=item.id=0x536c2;
    item.type=ENUM_FORM_ID::kARMO;
    for(int j=0;j<27;++j){
        ++copy.refFormId;
        OnItemDropped(copy,Clock::now()-30s);
    }
    PlaceNearbyDrops(session);
    assert(dh.creates==1 && g_incomingDrops.empty());
    copy.count=1;
    OnItemDropped(copy,Clock::now());
    PlaceNearbyDrops(session);
    assert(dh.creates==2 && !drop.disabled);
    OnDropTaken({183,182,copy.refFormId});
    assert(drop.disabled && drop.deleted);
    OnItemDropped(copy,Clock::now()); ResetDrops(); PlaceNearbyDrops(session);
    assert(dh.creates==2);
    OnItemDropped(copy,Clock::now()); PlaceNearbyDrops(session+1);
    assert(g_incomingDrops.empty() && dh.creates==2);
    ++copy.space; OnItemDropped(copy,Clock::now()); PlaceNearbyDrops(session); --copy.space;
    dh.fail=true; OnItemDropped(copy,Clock::now()); PlaceNearbyDrops(session); dh.fail=false;
    item.type=ENUM_FORM_ID::kNPC_; OnItemDropped(copy,Clock::now()); PlaceNearbyDrops(session);
    item.type=ENUM_FORM_ID::kMISC;
    copy.count=32768; OnItemDropped(copy,Clock::now()); PlaceNearbyDrops(session);
    assert(dh.creates==2 && g_incomingDrops.empty() && g_dropCopies.empty());
    std::puts("World drops: ground checks, inventory isolation, stack, mods, pickup, range and session passed.");
}
"""
run_check(cpp, "drop-check-")
