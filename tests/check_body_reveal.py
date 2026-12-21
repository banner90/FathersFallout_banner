"""Exercise the actual player reveal, equip and resend code with a clock and fake inventory."""
from pathlib import Path
from msvc_check import run_check

source = (Path(__file__).resolve().parents[1] / "client-ng/src/sync/CoopSync.cpp").read_text(encoding="utf-8")
wire = (Path(__file__).resolve().parents[1] / "client-ng/src/network/NetworkClient.h").read_text(encoding="utf-8")


def section(a, b):
    start = source.index(a)
    return source[start:source.index(b, start)]


assert "ResetBodyEquipment();" in section("void OnGameLoaded()", "void OnDisconnected()")
assert "ResetBodyEquipment();" in section("void OnDisconnected()", "bool GetPlayerVitals(")
assert "before->count && !after->count" in source
assert "ObservePlayerArmor(m->senderId, m->inArmor != 0, item.receivedAt);" in source
session_change = section("if (g_outfitSession && g_outfitSession != session) {", "\n        }")
assert "ResetBodyEquipment();" in session_change and "ResetDrops();" in session_change
cpp = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

using namespace std::chrono_literals;
struct Clock {
    using duration = std::chrono::steady_clock::duration;
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{100s};
    static time_point now(){return t;}
};
constexpr uint32_t player = 45, id = 0xff0039da, clothes = 100, frame = 101, hand = 102;
constexpr uint32_t accessory = 103, vaultSuit = 0x0001EED7, kDynamicFormIdStart = 0xFF000000;
struct { bool equipment=true; } g_settings;
struct { int applied=0; } g_stats;
int sent = 0, respawns = 0;
std::string reason;
namespace REX {
template<class... T> void WARN(T...) {}
template<class... T> void INFO(T...) {}
void INFO(const char*,uint32_t,uint32_t,int64_t,bool,bool,const char* why){reason=why;}
}
namespace RE {
enum class ENUM_FORM_ID {kWEAP, kARMO};
struct TESBoundObject {
    uint32_t fid;
    ENUM_FORM_ID GetFormType() const {return fid==hand?ENUM_FORM_ID::kWEAP:ENUM_FORM_ID::kARMO;}
    uint32_t GetFormID() const {return fid;}
    struct { uint32_t bipedObjectSlots; } bipedModelData;
} item{clothes,{8}}, pa{frame,{8}}, held{hand,{}}, ring{accessory,{1u<<21}}, suit{vaultSuit,{8}};
using TESForm=TESBoundObject;
using TESObjectARMO=TESBoundObject;
struct TBO_InstanceData {};
struct BGSObjectInstance {TESBoundObject* obj; BGSObjectInstance(TESBoundObject* o, TBO_InstanceData*):obj(o){}};
struct NiAVObject {bool hidden=false;void SetAppCulled(bool c){hidden=c;}} root;
struct Actor {
    bool loaded=true,worn=false;
    bool inventoryList=true;
    int count=0,attempts=0,failures=0,heldCount=0,suitCount=0,ringCount=0;
    bool suitWorn=false,ringWorn=false;
    uint32_t GetFormID(){return id;}
    NiAVObject* Get3D(){return loaded? &root:nullptr;}
    bool GetWeaponMagicDrawn(){return false;}
    void DrawWeaponMagicHands(bool){}
    void Reset3D(bool,int,bool,int){}
    int& countOf(TESBoundObject* obj){
        assert(obj==&held || obj==&item || obj==&suit || obj==&ring);
        return obj==&held?heldCount:obj==&suit?suitCount:obj==&ring?ringCount:count;
    }
    int GetInventoryObjectCount(TESBoundObject* obj){return countOf(obj);}
} body, local;
struct PlayerCharacter {static Actor* GetSingleton(){return &local;}};
namespace PowerArmor {
    bool in=false;
    bool PlayerInPowerArmor(){return in;}
}
struct ActorEquipManager {
    static ActorEquipManager* GetSingleton(){static ActorEquipManager m;return &m;}
    bool EquipObject(Actor* a, BGSObjectInstance& inst,int,int,void*,bool,bool,bool,bool,bool){
        assert(inst.obj!=&pa);
        assert(a==&body && a->countOf(inst.obj)>0);
        if(inst.obj==&held) return true;
        if(inst.obj==&ring) return a->ringWorn=true;
        if(inst.obj==&suit) return a->suitWorn=(++a->attempts > a->failures);
        return a->worn=(++a->attempts > a->failures);
    }
};
}
enum class MessageType {CoopEquipment};
#pragma pack(push, 1)
""" + wire[wire.index("struct CoopModEntry {"):wire.index("struct CoopContainerChangeMsg {")] + \
    wire[wire.index("struct CoopEquipmentMsg {"):wire.index("struct CoopItemDroppedMsg {")] + r"""
#pragma pack(pop)
static_assert(sizeof(CoopEquipmentMsg)==300 && sizeof(CoopArmoredEquipmentMsg)==308);
struct CoopInboxItem {
    Clock::time_point receivedAt;
    std::vector<uint8_t> payload;
    MessageType type=MessageType::CoopEquipment;
};
namespace LoadOrder {
    bool known=true;
    bool Known(uint32_t){return known;}
    uint32_t ToLocal(uint32_t sender, uint32_t f){
        assert(sender==player);
        return f==400?clothes:f==401?0:f;
    }
}
template<class T>
""" + section("const T* As(const CoopInboxItem&", "template <class T>") + r"""
template<class T>
""" + section("T* Mut(CoopInboxItem&", "case MessageType::CoopDynamicActor:") + \
    section("case MessageType::CoopEquipment:\n                if (auto* m = Mut<", "case MessageType::CoopNpcEquipment:") + r"""
    }
}
template<class T>CoopInboxItem packet(const T& msg){
    auto bytes=reinterpret_cast<const uint8_t*>(&msg);
    CoopInboxItem result{Clock::now(), {bytes,bytes+sizeof(msg)}};
    Mut<CoopEquipmentMsg>(result)->senderId=player;
    return result;
}
template<class T>T* LookupForm(uint32_t f){
    if constexpr(std::is_same_v<T,RE::Actor>) return f==id?&RE::body:nullptr;
    else return f==clothes?&RE::item:f==frame?&RE::pa:f==hand?&RE::held:
        f==vaultSuit?&RE::suit:f==accessory?&RE::ring:nullptr;
}
std::vector<std::pair<uint32_t,uint32_t>> GetBodies(){return {{player,id}};}
std::vector<uint32_t> CollectEquipped(RE::Actor* a){
    std::vector<uint32_t> worn;
    if(a->worn) worn.push_back(clothes);
    if(a->ringWorn) worn.push_back(accessory);
    if(a->suitWorn) worn.push_back(vaultSuit);
    return worn;
}
std::unordered_map<uint32_t,int> CollectContents(RE::Actor* a){
    return {{clothes,a->count},{hand,a->heldCount},{vaultSuit,a->suitCount},{accessory,a->ringCount}};
}
void AddItems(RE::Actor* a,RE::TESBoundObject* obj,int n){
    assert(a==&RE::body);a->countOf(obj)+=n;
}
void RemoveItems(RE::Actor* a,RE::TESBoundObject* obj,int n){
    assert(a==&RE::body);a->countOf(obj)-=n;
    if(obj==&RE::item)a->worn=false;
    if(obj==&RE::suit)a->suitWorn=false;
    if(obj==&RE::ring)a->ringWorn=false;
}
bool IsPowerArmorItem(RE::TESForm* obj){return obj==&RE::pa;}
uint32_t ReadEquippedWeaponMods(RE::Actor*,CoopModEntry*,uint8_t&){return 0;}
CoopInboxItem lastSent;
template<class T>void Send(MessageType,const T& msg){++sent;lastSent=packet(msg);}
namespace GraphOverride{void AllowWeaponSwap(RE::Actor*){}}
namespace Activity{bool usingFrame=false; bool UsingLocalFrame(){return usingFrame;}}
namespace Appearance{void RequestRespawn(uint32_t){++respawns;}}
std::unordered_map<uint32_t,RE::NiAVObject*> g_bodyGoreChecked;
""" + section("std::vector<uint32_t> ModKey(", "// A weapon with its player's mods") + r"""
bool GiveModdedWeapon(RE::Actor*,RE::TESBoundObject*,const WantMods&){return true;}
RE::TBO_InstanceData* StackInstance(RE::Actor*,RE::TESBoundObject*,uint32_t&){return nullptr;}
bool EquipmentSettled(uint32_t,uint32_t);
""" + section("std::vector<RE::TESBoundObject*> MissingClothing(", "// ---------- combat") + \
    section("static void ResetBodyEquipment()\n    {", "void OnGameLoaded()") + \
    section("static bool WaitForFirstOutfit(", "bool TakeNpcRedraw(") + r"""
namespace Authority {uint32_t MyId(){return 46;}}
void SendPluginList(){}
void peerHello(){
    struct {bool isReply=false;uint32_t senderId=player;} m;
""" + section("if (!m.isReply && m.senderId != Authority::MyId())", "Authority::SetRemoteRadius") + r"""
}
void dispatch(const CoopInboxItem& item) {
    switch(MessageType::CoopEquipment){
""" + section("case MessageType::CoopEquipment:\n                if (auto* m = As<", "case MessageType::CoopPlayerDamage:") + r"""
    }
}
void outfit(std::initializer_list<uint32_t> forms,Clock::duration lag=0ms) {
    CoopEquipmentMsg msg{};
    for(auto f:forms)msg.forms[msg.count++]=f;
    auto item=packet(msg);
    item.receivedAt-=lag;
    dispatch(item);
}
CoopInboxItem armored(uint32_t torso,std::initializer_list<uint32_t> forms={hand}){
    CoopArmoredEquipmentMsg msg{{},CoopArmoredEquipmentMsg::kTag,torso};
    for(auto f:forms)msg.equipment.forms[msg.equipment.count++]=f;
    return packet(msg);
}
void receive(bool empty=false,Clock::duration lag=0ms) {
    if(empty)outfit({},lag);else outfit({clothes},lag);
}
void begin(bool loaded=true){
    ResetBodyEquipment();
    reason.clear();
    RE::body={}; RE::root={};
    RE::body.loaded=loaded;
    UpdateBodyReveal(player,&RE::body,true);
}
void refresh(){UpdateBodyReveal(player,&RE::body,false);}
void apply(){ApplyEquipmentToBodies(); refresh();}
int main(){
    using RE::root;
    using RE::body;
    for(auto ms : {17ms,190ms,555ms,1585ms,5100ms}){
        begin(); assert(root.hidden);
        Clock::t+=ms; refresh(); assert(root.hidden);
        receive(); refresh(); assert(root.hidden);
        apply();assert(!root.hidden && body.worn && reason=="applied");
    }
    begin(false);Clock::t+=1585ms;body.loaded=true;refresh();assert(root.hidden);
    Clock::t+=5s;receive();apply();assert(!root.hidden && body.worn);
    begin();body.worn=true;body.count=1;
    receive(true);refresh();assert(root.hidden);apply();
    assert(!root.hidden && reason=="confirmed-empty" && !body.worn);
    // Fresh body in armor, with no last outfit. The actual two-weapon case also
    // needs a torso, not a frame. Repeats and a re-bound actor must not stack suits.
    begin();outfit({frame,hand});apply();
    assert(!root.hidden && reason=="applied" && body.suitWorn && body.suitCount==1 && body.heldCount==1);
    assert(!g_wantMods.at(player).explicitlyEmpty && g_wantMods.at(player).displayTorso==vaultSuit);
    Clock::t+=5s;outfit({hand,frame});apply();assert(body.suitCount==1 && body.attempts==1);
    body={};UpdateBodyReveal(player,&body,true);apply();assert(!root.hidden && body.suitWorn && body.suitCount==1);
    outfit({clothes});Clock::t+=1s;apply();assert(body.worn && !body.suitCount && !body.heldCount);
    // The real suit is also an ordinary item and must not be deleted at exit.
    begin();outfit({frame});apply();assert(body.suitWorn);
    outfit({vaultSuit});Clock::t+=1s;apply();assert(body.suitWorn && body.suitCount==1);
    assert(!g_wantMods.at(player).displayTorso);
    // Do not confuse an accessory with an outfit. An explicit empty snapshot
    // removes the substitute even if an armor status heartbeat is still fresh.
    begin();outfit({frame,accessory});apply();assert(body.ringWorn && body.suitWorn);
    ObservePlayerArmor(player,true,Clock::now());
    outfit({});Clock::t+=1s;apply();assert(!body.suitCount && !body.ringWorn && !root.hidden);
    ObservePlayerArmor(player,true,Clock::now());assert(!g_wantMods.at(player).displayTorso);
    // Remember a genuine ordinary torso by player across rebinds and stale snapshots.
    begin();receive();apply();assert(body.worn);
    outfit({frame,hand});Clock::t+=1s;apply();
    assert(body.worn && body.heldCount==1 && !root.hidden && g_wantMods.at(player).displayTorso==clothes);
    Clock::t+=7s;body={};UpdateBodyReveal(player,&body,true);assert(!g_wantEquip.contains(player));
    outfit({frame});apply();assert(body.worn && !body.suitWorn && !body.heldCount);
    outfit({hand});Clock::t+=1s;apply();assert(!body.worn && !body.suitWorn && body.heldCount==1);
    outfit({clothes,frame});Clock::t+=1s;apply();assert(body.worn && !body.heldCount);
    assert(!g_wantMods.at(player).displayTorso);
    outfit({frame},8s);Clock::t+=1s;apply();assert(!g_wantMods.at(player).displayTorso);
    outfit({});Clock::t+=1s;apply();assert(!body.worn && !g_outfitHints.at(player).torso);
    // Independent status and equipment packets can arrive in either order.
    begin();outfit({hand});ObservePlayerArmor(player,true,Clock::now());apply();
    assert(body.suitWorn && body.heldCount);
    ObservePlayerArmor(player,false,Clock::now());Clock::t+=1s;apply();assert(!body.suitWorn && body.heldCount);
    begin();ObservePlayerArmor(player,true,Clock::now());outfit({hand});apply();assert(body.suitWorn);
    Clock::t+=7s;outfit({hand});apply();Clock::t+=1s;apply();assert(!body.suitWorn);
    ObservePlayerArmor(player,true,Clock::now()-8s);assert(!g_wantMods.at(player).displayTorso);
    // No cached clothing inherited across players or save/session resets.
    begin();g_outfitHints[player+1].torso=clothes;outfit({frame});apply();assert(body.suitWorn && !body.worn);
    begin();outfit({clothes});apply();begin();outfit({frame});apply();assert(body.suitWorn && !body.worn);
    // Equipment can precede position. A player leaving the roster invalidates
    // both their remembered torso and any resolved target with the same ID.
    begin();outfit({clothes});
    std::unordered_map<uint32_t,int> peers;
    PruneOutfitHints(peers);assert(g_outfitHints.at(player).torso==clothes);
    peers[player]=1;PruneOutfitHints(peers);peers.clear();PruneOutfitHints(peers);
    assert(g_outfitHints.empty() && g_wantMods.empty() && g_wantEquip.empty());
    outfit({frame,hand});apply();assert(body.suitWorn && !body.worn);
    Clock::t+=7s;PruneOutfitHints(peers);assert(g_outfitHints.empty());
    // A cached suit that conflicts with a current accessory is not usable.
    begin();RE::item.bipedModelData.bipedObjectSlots|=1u<<21;
    outfit({clothes});outfit({frame,accessory});apply();
    assert(body.suitWorn && body.ringWorn && !body.worn);
    RE::item.bipedModelData.bipedObjectSlots=8;
    // First reveal must still wait if equipping the replacement actually failed.
    begin();body.failures=1;outfit({frame});apply();assert(root.hidden && !body.suitWorn);
    Clock::t+=250ms;apply();assert(body.suitWorn && body.suitCount==1);
    Clock::t+=1500ms;apply();assert(!root.hidden);
    begin();Clock::t+=6499ms;refresh();assert(root.hidden);
    Clock::t+=1ms;refresh();assert(!root.hidden && reason=="timeout-no-snapshot");
    receive();apply();assert(!root.hidden && body.worn);
    begin();body.failures=1;receive();apply();assert(root.hidden && body.attempts==1);
    Clock::t+=249ms;apply();assert(root.hidden && body.attempts==1);
    Clock::t+=1ms;apply();assert(body.worn && body.attempts==2);
    Clock::t+=1500ms;apply();assert(!root.hidden && reason=="applied");
    begin();body.failures=99;receive();apply();
    for(int i=0;i<64;++i){Clock::t+=100ms;apply();assert(root.hidden);}
    Clock::t+=100ms;apply();
    assert(!root.hidden && reason=="timeout-not-applied" && body.attempts==2 && respawns==0);
    begin();receive();apply();assert(!root.hidden);
    g_periodicFixes[id]=6;
    UpdateBodyReveal(player,&body,true);assert(root.hidden && !g_appliedEquip.contains(id));
    assert(!g_equipVerify.contains(id) && !g_periodicFixes.contains(id));
    apply();assert(!root.hidden);
    Clock::t+=7s;UpdateBodyReveal(player,&body,true);assert(root.hidden && !g_wantEquip.contains(player));
    receive(true,8s);apply();assert(root.hidden && !g_wantEquip.contains(player));
    g_settings.equipment=false;refresh();assert(!root.hidden && reason=="disabled");
    begin();assert(!root.hidden);
    g_settings.equipment=true;begin();receive();apply();
    ResetBodyEquipment();assert(g_bodyVis.empty() && g_wantEquip.empty() && g_equipVerify.empty());
    assert(g_outfitHints.empty() && !g_outfitSession);
    // Wearer and observer have separate sessions. The observer joins after the
    // frame has hidden every ordinary item, even before the type 113 heartbeat.
    RE::local.worn=true; PollLocalEquipment();
    assert(lastSent.payload.size()==300 && g_localOutfit.torso==clothes);
    RE::local.worn=false; PollLocalEquipment(); // short gap in the entry animation
    assert(!As<CoopArmoredEquipmentMsg>(lastSent));
    Clock::t+=2s; RE::PowerArmor::in=true; PollLocalEquipment();
    assert(As<CoopArmoredEquipmentMsg>(lastSent)->preArmorTorso==clothes);
    assert(!As<CoopEquipmentMsg>(lastSent)->count); // hint is never inventory
    sent=0; peerHello();PollLocalEquipment();assert(sent==1);
    Clock::t+=1500ms;PollLocalEquipment();assert(sent==2);
    Clock::t+=5s;PollLocalEquipment();assert(sent==3);
    const auto late=lastSent;
    assert(As<CoopArmoredEquipmentMsg>(late)->preArmorTorso==clothes);
    RE::PowerArmor::in=false;PollLocalEquipment();
    assert(sent==4 && lastSent.payload.size()==300);
    begin();dispatch(late);apply();
    assert(!root.hidden && body.worn && body.count==1 && !body.suitCount);
    assert(std::string(g_wantMods.at(player).displaySource)=="sender" && !g_outfitHints.at(player).torso);
    ObservePlayerArmor(player,true,Clock::now());dispatch(late);apply();
    assert(body.count==1 && body.attempts==1);
    dispatch(lastSent);Clock::t+=1s;apply();assert(!body.worn && !body.suitWorn);
    // An explicit sender hint beats a cached torso; actual worn clothes win
    // over both. Keep a real 111 suit distinguishable from the generic fallback.
    begin();outfit({vaultSuit});dispatch(armored(clothes,{frame,hand}));apply();
    assert(body.worn && !body.suitWorn && body.heldCount==1);
    begin();dispatch(armored(clothes,{vaultSuit,frame}));apply();
    assert(body.suitWorn && !body.worn && !g_wantMods.at(player).displayTorso);
    begin();dispatch(armored(vaultSuit));apply();
    assert(body.suitWorn && std::string(g_wantMods.at(player).displaySource)=="sender");
    begin();RE::item.bipedModelData.bipedObjectSlots|=1u<<21;
    dispatch(armored(clothes,{accessory}));apply();
    assert(body.suitWorn && body.ringWorn && !body.worn);
    RE::item.bipedModelData.bipedObjectSlots=8;
    // Prefix-only, invalid, truncated, stale and untranslated data must never
    // be taken for legitimate, wearable body clothing.
    for(auto invalid:{frame,hand,accessory,0u,kDynamicFormIdStart,999u}){
        begin();dispatch(armored(invalid));apply();
        assert(body.suitWorn && !body.worn && std::string(g_wantMods.at(player).displaySource)=="vault-111");
    }
    begin();auto bad=armored(clothes);Mut<CoopArmoredEquipmentMsg>(bad)->tag=123;
    dispatch(bad);apply();assert(!body.worn && !body.suitWorn);
    begin();bad=armored(clothes);bad.payload.pop_back();
    dispatch(bad);apply();assert(!body.worn && !body.suitWorn);
    begin();bad=armored(clothes);bad.receivedAt-=7s;
    dispatch(bad);assert(!g_wantMods.contains(player));
    begin();auto mapped=armored(400);TranslateInbound(mapped,player);
    dispatch(mapped);apply();assert(body.worn && !body.suitWorn);
    begin();auto missing=armored(401);TranslateInbound(missing,player);
    dispatch(missing);apply();assert(!body.worn && body.suitWorn);
    begin();LoadOrder::known=false;dispatch(armored(0x01000064));
    assert(!g_wantMods.at(player).preArmorTorso);LoadOrder::known=true;
    // An unknown cold start must not borrow the outfit of a previous save.
    begin();RE::PowerArmor::in=true;PollLocalEquipment();
    assert(!As<CoopArmoredEquipmentMsg>(lastSent)->preArmorTorso);
    outfit({clothes});dispatch(lastSent);apply();assert(body.suitWorn && !body.worn);
    begin();RE::PowerArmor::in=false;RE::local.worn=true;PollLocalEquipment();
    RE::local.worn=false;PollLocalEquipment();Clock::t+=6s;
    RE::PowerArmor::in=true;PollLocalEquipment();
    assert(!As<CoopArmoredEquipmentMsg>(lastSent)->preArmorTorso);
    // Timings sampled from four actual frame interactions. Test the worst
    // case where ordinary clothing disappears at the start of the animation.
    for(auto duration : {8344ms,3482ms,8382ms,8381ms,12000ms}){
        begin();RE::PowerArmor::in=false;RE::local.worn=true;PollLocalEquipment();
        RE::local.worn=false;PollLocalEquipment();
        Activity::usingFrame=true;
        if(duration>=5s){
            Clock::t+=5s;PollLocalEquipment();
            Activity::usingFrame=false;
            Clock::t+=duration-5s;
        }else Clock::t+=duration;
        RE::PowerArmor::in=true;PollLocalEquipment();
        assert(As<CoopArmoredEquipmentMsg>(lastSent)->preArmorTorso==(duration<12s?clothes:0));
        Activity::usingFrame=false;
    }
    RE::PowerArmor::in=false;begin();RE::local.inventoryList=false;sent=0;
    PollLocalEquipment();assert(!sent);RE::local.inventoryList=true;
    sent=0;PollLocalEquipment();peerHello();PollLocalEquipment();assert(sent==2);
    peerHello();Clock::t+=1499ms;PollLocalEquipment();assert(sent==2);
    Clock::t+=1ms; PollLocalEquipment();assert(sent==3);
    Clock::t+=1500ms;PollLocalEquipment();assert(sent==3);
    Clock::t+=3500ms;PollLocalEquipment();assert(sent==4);
    std::puts("Body reveal passed: first 3D, clothing retry, PA hint relay, late join, legacy, load order, reset, hello replay");
}
"""
run_check(cpp, "body-reveal-")
