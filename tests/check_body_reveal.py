"""Exercise the actual player reveal, equip and resend code with a clock and fake inventory."""
from pathlib import Path
from msvc_check import run_check

source = (Path(__file__).resolve().parents[1] / "client-ng/src/sync/CoopSync.cpp").read_text(encoding="utf-8")


def section(a, b):
    start = source.index(a)
    return source[start:source.index(b, start)]


assert "ResetBodyEquipment();" in section("void OnGameLoaded()", "void OnDisconnected()")
assert "ResetBodyEquipment();" in section("void OnDisconnected()", "bool GetPlayerVitals(")
assert "before->count && !after->count" in source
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
} item{clothes}, pa{frame}, held{hand};
using TESForm=TESBoundObject;
struct TBO_InstanceData {};
struct BGSObjectInstance {TESBoundObject* obj; BGSObjectInstance(TESBoundObject* o, TBO_InstanceData*):obj(o){}};
struct NiAVObject {bool hidden=false;void SetAppCulled(bool c){hidden=c;}} root;
struct Actor {
    bool loaded=true,worn=false;
    int count=0,attempts=0,failures=0,heldCount=0;
    uint32_t GetFormID(){return id;}
    NiAVObject* Get3D(){return loaded? &root:nullptr;}
    bool GetWeaponMagicDrawn(){return false;}
    void DrawWeaponMagicHands(bool){}
    void Reset3D(bool,int,bool,int){}
    int GetInventoryObjectCount(TESBoundObject* obj){return obj==&held?heldCount:count;}
} body;
struct PlayerCharacter {static Actor* GetSingleton(){return &body;}};
struct ActorEquipManager {
    static ActorEquipManager* GetSingleton(){static ActorEquipManager m;return &m;}
    bool EquipObject(Actor* a, BGSObjectInstance& inst,int,int,void*,bool,bool,bool,bool,bool){
        assert(inst.obj!=&pa);
        if(inst.obj==&held) return true;
        return a->worn=(++a->attempts > a->failures);
    }
};
}
enum class MessageType {CoopEquipment};
constexpr unsigned kMaxItemMods=4;
struct CoopModEntry {uint32_t modFormId{}; unsigned index{};};
struct CoopEquipmentMsg {
    uint32_t senderId=player;
    uint8_t count{},numWeaponMods{};
    uint32_t forms[24]{},weaponFormId{};
    CoopModEntry weaponMods[kMaxItemMods]{};
};
struct Inbox {Clock::time_point receivedAt; CoopEquipmentMsg packet;};
template<class T>const T* As(const Inbox& i){return &i.packet;}
template<class T>T* LookupForm(uint32_t f){
    if constexpr(std::is_same_v<T,RE::Actor>) return f==id?&RE::body:nullptr;
    else return f==clothes?&RE::item:f==frame?&RE::pa:f==hand?&RE::held:nullptr;
}
std::vector<std::pair<uint32_t,uint32_t>> GetBodies(){return {{player,id}};}
std::vector<uint32_t> CollectEquipped(RE::Actor* a){return a->worn?std::vector<uint32_t>{clothes}:std::vector<uint32_t>{};}
std::unordered_map<uint32_t,int> CollectContents(RE::Actor* a){return {{clothes,a->count},{hand,a->heldCount}};}
void AddItems(RE::Actor* a,RE::TESBoundObject* obj,int n){
    if(obj==&RE::held)a->heldCount+=n; else a->count+=n;
}
void RemoveItems(RE::Actor* a,RE::TESBoundObject* obj,int n){
    if(obj==&RE::held)a->heldCount-=n; else {a->count-=n;a->worn=false;}
}
bool IsPowerArmorItem(RE::TESForm* obj){return obj==&RE::pa;}
uint32_t ReadEquippedWeaponMods(RE::Actor*,CoopModEntry*,uint8_t&){return 0;}
void Send(MessageType,CoopEquipmentMsg&){++sent;}
namespace GraphOverride{void AllowWeaponSwap(RE::Actor*){}}
namespace Appearance{void RequestRespawn(uint32_t){++respawns;}}
std::unordered_map<uint32_t,RE::NiAVObject*> g_bodyGoreChecked;
""" + section("std::vector<uint32_t> ModKey(", "// A weapon with its player's mods") + r"""
bool GiveModdedWeapon(RE::Actor*,RE::TESBoundObject*,const WantMods&){return true;}
RE::TBO_InstanceData* StackInstance(RE::Actor*,RE::TESBoundObject*,uint32_t&){return nullptr;}
bool EquipmentSettled(uint32_t,uint32_t);
""" + section("std::vector<RE::TESBoundObject*> MissingClothing(", "// ---------- combat") + \
    section("static void ResetBodyEquipment()", "void OnGameLoaded()") + \
    section("static bool WaitForFirstOutfit(", "bool TakeNpcRedraw(") + r"""
namespace Authority {uint32_t MyId(){return 46;}}
void SendPluginList(){}
void peerHello(){
    struct {bool isReply=false;uint32_t senderId=player;} m;
""" + section("if (!m.isReply && m.senderId != Authority::MyId())", "Authority::SetRemoteRadius") + r"""
}
void outfit(std::initializer_list<uint32_t> forms,Clock::duration lag=0ms) {
    Inbox item{Clock::now()-lag,{}};
    for(auto f:forms)item.packet.forms[item.packet.count++]=f;
    switch(MessageType::CoopEquipment){
""" + section("case MessageType::CoopEquipment:\n                if (auto* m = As<", "case MessageType::CoopPlayerDamage:") + r"""
    }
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
    // A newly bound body can already have clothing when the first snapshot is PA-only.
    begin();body.worn=true;body.count=1;
    outfit({frame});apply();
    assert(!root.hidden && body.worn && reason=="applied" && !g_wantMods.at(player).explicitlyEmpty);
    Clock::t+=1s;outfit({});apply();assert(!body.worn && !body.count && !root.hidden);
    begin();outfit({frame});apply();assert(!root.hidden && !body.worn);
    begin();receive();apply();assert(body.worn);
    outfit({frame,hand});Clock::t+=1s;apply();
    assert(body.worn && body.heldCount==1 && !root.hidden);
    outfit({frame});Clock::t+=1s;apply();assert(body.worn && !body.heldCount);
    outfit({hand});Clock::t+=1s;apply();assert(!body.worn && body.heldCount==1);
    outfit({clothes,frame});Clock::t+=1s;apply();assert(body.worn && !body.heldCount);
    assert(!g_wantMods.at(player).keepClothing);
    outfit({frame},8s);Clock::t+=1s;apply();assert(!g_wantMods.at(player).keepClothing);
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
    sent=0;PollLocalEquipment();peerHello();PollLocalEquipment();assert(sent==2);
    peerHello();Clock::t+=1499ms;PollLocalEquipment();assert(sent==2);
    Clock::t+=1ms; PollLocalEquipment();assert(sent==3);
    Clock::t+=1500ms;PollLocalEquipment();assert(sent==3);
    Clock::t+=3500ms;PollLocalEquipment();assert(sent==4);
    std::puts("Body reveal passed: first 3D, delayed/empty/absent snapshots, clothing retry, PA fallback, reuse, reset, hello replay");
}
"""
run_check(cpp, "body-reveal-")
