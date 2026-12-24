"""Exercise the production NPC lifecycle with a fake clock, actor handles and engine calls."""
from pathlib import Path
from msvc_check import run_check

root = Path(__file__).resolve().parents[1]
src = root / "client-ng/src"
wire = (src / "network/NetworkClient.h").read_text(encoding="utf-8")
code = (src / "sync/NpcLife.cpp").read_text(encoding="utf-8")
header = (src / "sync/NpcLife.h").read_text(encoding="utf-8")
main = (src / "main.cpp").read_text(encoding="utf-8")
coop = (src / "sync/CoopSync.cpp").read_text(encoding="utf-8")
assert 'NpcLife::Encode(actor, msg);' in main
assert 'NpcLife::Update(actor, owner, fid, s, allowPose)' in main
assert 'NpcLife::Release(localFid)' in main and 'NpcLife::BeforeSave()' in main
assert 'NpcLife::Clear(true)' in coop and 'NpcLife::Clear(false)' in coop
assert main.index('ReleaseAllDriven();',main.index('if (s_sentAppearance)')) < main.index('Coop::OnDisconnected();')
assert 'NpcLife::Paused(npc)' in coop and 'if (hostDead)' not in coop
pull = main[main.index("static void PullHostNpc("):main.index("static void HideNpcsTheHostLacks(")]
assert "PullHostNpc(actor, s);" in main
# Include the real expiration check and end-of-frame ownership sweep. The
# fixture supplies actors, spawn identity and the engine side of ReleaseDriven.
network = (src / "network/NetworkClient.cpp").read_text(encoding="utf-8")
expiry = network[network.index("std::unordered_map<uint64_t, NpcStateMsg> NetworkClient::GetRemoteNpcs()"):
                 network.index("std::vector<CoopInboxItem> NetworkClient::DrainCoopInbox()")]
sweep = main[main.index("for (auto it = g_drivenRefs.begin();", main.index("static void NpcsSync()\n")):
             main.index("static void SpawnDummy()\n")]
assert "NpcLife::PruneGaps(allowGap);" in main and "NpcLife::Clear(false);" in main
cpp = r"""
#include <cassert>
#include <cstdio>
#include <chrono>
#include <cstdint>
#include <cmath>
#include <unordered_map>
#include <unordered_set>
#include <mutex>
#include <cstdlib>
using namespace std::chrono_literals;
struct FakeClock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{100s};
    static time_point now(){return t;}
};
#undef assert
#define assert(a) do{if(!(a)){std::fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#a); std::exit(1);}}while(false)
namespace Network {
""" + wire[wire.index("constexpr uint8_t kNpcWeaponDrawn"):wire.index("\n};",wire.index("struct NpcStateMsg"))+3]+r"""
}
namespace RE {
enum class ACTOR_LIFE_STATE { kAlive=0, kDying=1, kDead=2, kUnconscious=3, kReanimate=4,
                              kRecycle=5, kRestrained=6, kEssentialDown=7, kBleedout=8 };
using L = ACTOR_LIFE_STATE;
struct NiPoint3 { float x{},y{},z{}; };
struct Actor;
struct ObjectRefHandle {
    Actor* ptr{};
    struct Ref {
        Actor* ptr;
        Actor* get()const{return ptr;}
        explicit operator bool()const{return ptr!=nullptr;}
        Actor* operator->()const{return ptr;}
    };
    Ref get()const{return {ptr};}
    explicit operator bool()const{return ptr!=nullptr;}
};
struct ActorValue {
    int hp{};
    int* health=&hp;
    static ActorValue* GetSingleton(){static ActorValue v;return &v;}
};
struct Actor {
    enum class BOOL_FLAGS{ kEssential=1,kProtected=2,kNoBleedoutRecovery=4 };
    struct Flags {
        int value=0;
        bool any(BOOL_FLAGS f){return (value&int(f))!=0;}
        void set(BOOL_FLAGS f){value|=int(f);}
        void reset(BOOL_FLAGS f){value&=~int(f);}
    } boolFlags;
    uint32_t id=0xff002fbcu, owner=39,source=0xff003da2u;
    bool copy=true, guarded=true, essential=false, companion=false, seated=false, combat=false;
    bool deleted=false,disabled=false,loaded=true,canDie=true;
    L lifeState=L::kAlive;
    float hp=100;
    int kills=0,raises=0,down=0,up=0,stops=0,moves=0,healthWrites=0,enables=0;
    void Enable(bool){disabled=false;++enables;}
    ObjectRefHandle currentCombatTarget;
    NiPoint3 pos{};
    ObjectRefHandle GetHandle(){return {this};}
    bool IsDead(bool){return lifeState==L::kDead || lifeState==L::kBleedout || lifeState==L::kEssentialDown;}
    Actor* GetNPC(){return this;}
    bool IsEssential(){return essential;}
    bool IsProtected(){return guarded;}
    unsigned GetFormID(){return id;}
    bool IsDeleted(){return deleted;}
    bool IsDisabled(){return disabled;}
    bool Get3D(){return loaded;}
    float GetActorValue(int){return hp;}
    void RestoreActorValue(int,float delta){hp+=delta;}
    void SetLifeState(L next){
        if(next==L::kAlive){++up;assert(hp>0);}
        if(next==L::kEssentialDown) ++down;
        lifeState=next;
    }
    template<class T> T* As(){return this;}
    NiPoint3 GetPosition(){return pos;}
    void SetPosition(NiPoint3 p,bool){++moves;pos=p;}
    void InitiateDoNothingPackage(){}
    bool IsInCombat(){return combat;}
    void StopCombat(){combat=false;++stops;}
    void Resurrect(bool,bool){++raises;lifeState=L::kAlive;}
    void KillImpl(Actor*,float,bool,bool){++kills;if(canDie)lifeState=L::kDead;}
};
}
namespace RE {
struct PlayerCharacter {static Actor* GetSingleton(){static Actor p;return &p;}};
struct Console {static inline int calls=0;static void ExecuteCommand(const char*){++calls;}};
}
namespace REX{template<class... Args>void INFO(Args...){} template<class... Args>void WARN(Args...){}}
namespace Range {float Loaded(){return 1000.f;}}
bool IsHost(){return false;}
bool HostInMySpace(){return true;}
std::unordered_map<unsigned,FakeClock::time_point> g_lastPull;
std::unordered_map<unsigned,int> g_pullTries;
namespace F4MP {
namespace Coop {
void ReleaseNpcMirror(unsigned){}
void ApplyNpcHealth(RE::Actor* a,unsigned,unsigned,float hp){++a->healthWrites;if(a->lifeState==RE::L::kAlive)a->hp=hp;}
float GetHealth(RE::Actor* a){return a->hp;}
}
namespace DynamicActors {
constexpr unsigned kRuntimeIdStart=0xff000000;
RE::Actor* selected{};
std::unordered_map<unsigned,RE::Actor*> copies;
bool OwnerOf(unsigned id,unsigned& owner,unsigned& src){
    auto* a=copies.contains(id)?copies.at(id):selected;
    if(!a||!a->copy||a->id!=id)return false;
    owner=a->owner;src=a->source;return true;
}
RE::Actor* Resolve(unsigned owner,unsigned source){
    for(auto& [_,a]:copies)if(a->owner==owner&&a->source==source)return a;
    return selected&&selected->owner==owner&&selected->source==source?selected:nullptr;
}
bool IsOurCompanion(RE::Actor* a){return a->companion;}
}
namespace Activity {
void* SeatOf(RE::Actor* a){return a->seated ? a : nullptr;}
void Unseat(RE::Actor* a){a->seated=false;}
}
namespace GraphOverride{void AllowIdles(unsigned,int){}}
}
"""
cpp += "\n".join(line for line in (header+"\n"+code).splitlines() if not line.startswith(('#include "', '#pragma once'))).replace(
    "using Clock = std::chrono::steady_clock;", "using Clock = FakeClock;")
cpp += r"""
using namespace F4MP;
using namespace F4MP::NpcLife;
using namespace Network;
using RE::Actor;
using RE::L;
using Flag=Actor::BOOL_FLAGS;
auto& now=FakeClock::t;
NpcStateMsg report(L life, float hp=0){
    Actor sender;sender.lifeState=life;
    NpcStateMsg msg{};msg.flags=7;msg.health=hp;msg.x=500;
    Encode(&sender,msg);assert((msg.flags&7)==7);return msg;
}
""" + pull.replace("std::chrono::steady_clock::now()", "FakeClock::now()") + r"""
void testPull(){
    // p181 sent a confirmed death at positive HP for this unloaded sentry.
    Actor a;a.id=a.source=0x23aed4;a.owner=181;a.copy=false;a.loaded=false;
    a.disabled=true;a.hp=750;
    auto dead=report(L::kDead,669.8f);dead.flags=kNpcLifeKnown;
    auto up=report(L::kAlive,669.8f);
    auto legacy=up;legacy.flags=0;
    auto legacyDead=dead;legacyDead.flags=0;
    auto invalid=up;invalid.z=NAN;
    for(auto life:{L::kUnconscious,L::kAlive,L::kDead,L::kEssentialDown,L::kDying,L::kBleedout}){
        a.lifeState=life;
        for(auto msg:{dead,legacyDead,legacy,invalid,report(L::kBleedout),report(L::kEssentialDown),
                      report(L::kUnconscious,750),report(L::kDying,750),report(L::kAlive,0),
                      report(L::kAlive,INFINITY)}) PullHostNpc(&a,msg);
        if(life!=L::kAlive && life!=L::kDead) PullHostNpc(&a,up);
        assert(a.disabled && a.lifeState==life && a.hp==750 && !a.enables && !a.moves && !a.raises);
        assert(!RE::Console::calls && g_lastPull.empty() && g_pullTries.empty());
    }
    a.lifeState=L::kAlive;PullHostNpc(&a,up);
    assert(a.enables==1 && !a.disabled && !a.raises && a.moves==1 && a.pos.x==500);
    now+=11s;a.lifeState=L::kDead;PullHostNpc(&a,up);
    assert(a.raises==1 && a.moves==2 && RE::Console::calls==2 && g_pullTries[a.id]==2);
    // Already-loaded actors retain the existing legacy sync and corpse correction.
    a.loaded=true;assert(Update(&a,a.owner,a.source,legacy));
    a.lifeState=L::kDead;a.pos={};
    assert(!Update(&a,a.owner,a.source,dead));now+=6s;
    assert(!Update(&a,a.owner,a.source,dead) && a.moves==3 && a.pos.x==500 && a.pos.z==30);
    assert(a.raises==1 && RE::Console::calls==2);Release(a.id);
}
bool tick(Actor& a,NpcStateMsg msg){
    DynamicActors::selected=&a;
    now+=33ms;
    return Update(&a,a.owner,a.source,msg);
}
struct NetworkClient {
    std::mutex m_remoteMutex;
    std::unordered_map<uint64_t, NpcStateMsg> m_remoteNpcs;
    std::unordered_map<uint64_t, FakeClock::time_point> m_npcLastSeen;
    std::unordered_map<uint64_t, NpcStateMsg> GetRemoteNpcs();
};
""" + expiry.replace("std::chrono::steady_clock::now()", "FakeClock::now()") + r"""
std::unordered_map<uint32_t,RE::ObjectRefHandle> g_drivenRefs;
void ReleaseDriven(uint32_t id, bool keepPose){if(!keepPose)Release(id);}
void finishFrame(const std::unordered_map<uint64_t,NpcStateMsg>& npcs,bool allowGap=true){
    std::unordered_set<uint32_t> seen;
""" + sweep + r"""
void testStateGap(){
    // Dec 15, p45. Replay the three reported deaths with one shared interruption.
    NetworkClient net;
    Actor a[3];
    unsigned ids[]={0xff0033f1,0xff004c19,0xff002f20};
    unsigned refs[]={0xff003da2,0xff005553,0xff005242};
    auto dead=report(L::kDead,-20);dead.flags=kNpcLifeKnown;
    for(unsigned i=0;i<3;i++){
        auto& x=a[i];x.id=ids[i];x.source=refs[i];x.owner=45;
        DynamicActors::copies[x.id]=&x;
        g_drivenRefs[x.id]=x.GetHandle();
        auto key=(uint64_t(x.owner)<<32)|x.source;
        net.m_npcLastSeen[key]=now;net.m_remoteNpcs[key]=dead;
        for(int repeat=0;repeat<20;repeat++)assert(!Update(&x,x.owner,x.source,dead));
    }
    now+=3s;assert(net.GetRemoteNpcs().size()==3);
    now+=1ms;auto missing=net.GetRemoteNpcs();assert(missing.empty());
    finishFrame(missing);
    assert(g_drivenRefs.empty());
    now+=5s;PruneGaps(true);
    for(auto& x:a){
        assert(Paused(&x)&&x.lifeState==L::kEssentialDown&&x.down==1&&!x.up);
        assert(!Update(&x,x.owner,x.source,dead));
        assert(x.down==1&&!x.up&&!x.kills&&!x.raises);
    }
    now+=16s;PruneGaps(true); // a resumed stream no longer has a grace deadline
    for(auto& x:a){assert(Paused(&x)&&x.down==1&&!x.up);Release(x.id);}
    DynamicActors::copies.clear();
    for(int mode=0;mode<10;mode++){
        Actor x;x.combat=true;
        assert(!tick(x,dead)&&HoldForGap(&x));
        if(mode==0){now+=14999ms;PruneGaps(true);assert(Paused(&x));now+=1ms;PruneGaps(true);}
        if(mode==1){x.copy=false;PruneGaps(true);}
        if(mode==2){x.owner++;PruneGaps(true);}
        if(mode==3){x.source++;PruneGaps(true);}
        if(mode==4)PruneGaps(false); // travel
        if(mode==5)BeforeSave();
        if(mode==6)Clear(false); // disconnect
        if(mode==7){assert(tick(x,report(L::kAlive,50)));assert(x.hp==50);Release(x.id);}
        if(mode==8){Actor replacement;assert(tick(replacement,report(L::kAlive,50)));
            assert(!replacement.up&&!replacement.down&&!replacement.kills);Release(x.id);}
        if(mode==9){x.companion=true;PruneGaps(true);}
        assert(x.up==1&&!x.kills&&!x.raises&&!x.boolFlags.value&&!Paused(&x)&&mirrors.empty());
    }
    {
        Actor x;assert(!tick(x,dead)&&HoldForGap(&x));
        Clear(true);assert(!x.up&&mirrors.empty()); // no writes to pre-load handles
    }
    {
        Actor x;assert(!tick(x,dead)&&HoldForGap(&x));
        x.deleted=true;PruneGaps(true);assert(!x.up&&mirrors.empty());
    }
    {
        Actor x;assert(!tick(x,dead));g_drivenRefs[x.id]=x.GetHandle();
        // State was present but skipped for other reasons: not a network gap.
        finishFrame({{(uint64_t(x.owner)<<32)|x.source,dead}});
        assert(x.up==1&&mirrors.empty());
    }
    {
        Actor x,replacement;assert(!tick(x,dead)&&HoldForGap(&x));
        DynamicActors::copies[x.id]=&replacement; // same IDs and original handle still resolves
        PruneGaps(true);assert(mirrors.empty()&&!replacement.up&&!replacement.down&&!replacement.boolFlags.value);
        DynamicActors::copies.clear();
    }
    for(int mode=0;mode<4;mode++){
        Actor x;assert(!tick(x,dead)&&HoldForGap(&x));
        if(mode==0)x.loaded=false;
        if(mode==1)x.disabled=true;
        if(mode==2)x.lifeState=L::kDead;
        if(mode==3)x.lifeState=L::kBleedout;
        x.hp=-20;PruneGaps(true);
        assert(mirrors.empty()&&!x.up&&!x.raises&&!x.boolFlags.value&&x.hp==-20);
    }
    {
        Actor x;assert(!tick(x,dead)&&HoldForGap(&x));
        assert(!tick(x,report(L::kEssentialDown))&&!HoldForGap(&x));
        assert(tick(x,report(L::kAlive,65))&&x.hp==65&&!x.kills&&!x.boolFlags.value);
        Release(x.id);
    }
    for(int mode=0;mode<5;mode++){
        Actor x;auto msg=dead;
        if(mode==0)msg.flags=0; // legacy death
        if(mode==1)msg=report(L::kBleedout);
        if(mode==2)x.lifeState=L::kEssentialDown; // naturally down
        if(mode==3)x.source=0x79305; // companion
        if(mode==4)x.guarded=false;
        assert(!tick(x,msg)&&!HoldForGap(&x));Release(x.id);
    }
    DynamicActors::selected=nullptr;
}
int main(){
    testPull();
    testStateGap();
    assert(!Paused(nullptr));
    auto up=report(L::kAlive,50),dead=report(L::kDead),down=report(L::kEssentialDown),bleed=report(L::kBleedout);
    assert(!down.isDead && (down.flags&kNpcDown) && down.health>0);
    assert(!bleed.isDead && (bleed.flags&kNpcDown));
    assert(dead.isDead && (dead.flags&kNpcLifeKnown));
    for(auto life:{L::kDying,L::kUnconscious,L::kRestrained,L::kRecycle,L::kReanimate}){
        auto pending=report(life);assert(!pending.isDead && (pending.flags&kNpcLifePending));
        Actor a;assert(!tick(a,pending) && !a.down && !a.kills && !a.healthWrites);Release(a.id);
    }
    // Both observed sessions with the same three source references, six different local IDs.
    unsigned ids[2][3]={{0xff001209,0xff0029c1,0xff001753},{0xff002fbc,0xff0010f0,0xff001e0b}};
    unsigned refs[3]={0xff003da2,0xff005553,0xff005242};
    for(int pass=0;pass<2;pass++)for(int i=0;i<3;i++){
        Actor a;a.owner=pass?39:36;a.id=ids[pass][i];a.source=refs[i];a.combat=true;
        auto msg=pass?down:dead;
        if(!pass)msg.flags=0; // 0.30.3 legacy sender, ambiguous death
        for(int t=0;t<400;t++)assert(!tick(a,msg));
        assert(a.down==1 && a.kills==0 && a.raises==0 && a.moves==0 && a.stops==1);
        assert(Paused(&a) && a.boolFlags.any(Flag::kNoBleedoutRecovery));
        a.hp=0;
        assert(tick(a,up)&&tick(a,up)&&a.up==1&&a.hp==50&&!Paused(&a)&&!a.boolFlags.value);
        Release(a.id);
    }
    {
        Actor a; a.boolFlags.set(Flag::kNoBleedoutRecovery);
        assert(!tick(a,dead));now+=9s;assert(!tick(a,dead));
        assert(a.down==1 && !a.kills && !a.moves);
        assert(HasHeldPose());
        BeforeSave();assert(!HasHeldPose()&&a.up==1 && a.boolFlags.any(Flag::kNoBleedoutRecovery));
        assert(!Update(&a,a.owner,a.source,dead,false) && !HasHeldPose() && a.down==1);
        assert(!tick(a,dead));Clear(false);assert(a.up==2 && a.boolFlags.any(Flag::kNoBleedoutRecovery));
    }
    {
        Actor a; a.lifeState=L::kBleedout;
        assert(!MayRevive(&a,up));
        assert(!tick(a,bleed));now+=5s;assert(!tick(a,up));
        assert(!a.kills&&!a.up&&!a.raises&&!a.moves&&!a.healthWrites&&!a.boolFlags.value);
        a.lifeState=L::kAlive;assert(tick(a,up));Release(a.id);
    }
    for(int which=0;which<3;which++){
        Actor a;
        if(which==0)a.copy=false;
        if(which==1)a.companion=true;
        if(which==2)a.id=0x2f1f;
        assert(!tick(a,dead)&&!tick(a,down));
        assert(!a.down && !a.up && !a.kills && !a.boolFlags.value);Release(a.id);
    }
    {
        Actor oldActor,reused;assert(!tick(oldActor,down));assert(!Paused(&reused));
        assert(tick(reused,up));assert(oldActor.up==1&&!oldActor.boolFlags.value&&!reused.up);
        assert(!tick(reused,down));reused.owner=41;
        assert(tick(reused,up));assert(reused.up==1&&!reused.boolFlags.value);
        Release(reused.id);
    }
    {
        Actor a;a.guarded=false;a.canDie=false;
        for(int i=0;i<90;++i)assert(!tick(a,dead));
        assert(a.kills==2);
        now+=3s;assert(!tick(a,dead));now+=10s;assert(!tick(a,dead));
        assert(a.kills==3);assert(tick(a,up));assert(!tick(a,dead)&&a.kills==4);Release(a.id);
    }
    {
        Actor a;a.guarded=false;assert(!tick(a,dead));assert(a.kills==1);
        for(int i=0;i<3;i++){now+=6s;a.pos={};assert(!tick(a,dead));}
        assert(a.moves==2&&a.kills==1);
        assert(!tick(a,down));now+=5s;assert(!tick(a,down)&&!a.raises);
        assert(!tick(a,up));now+=4s;assert(tick(a,up)&&a.raises==1);Release(a.id);
    }
    {
        Actor a;assert(!tick(a,down));a.lifeState=L::kDead;assert(!tick(a,dead));
        assert(!a.up&&!a.boolFlags.value);Clear(true);assert(!Paused(&a));
    }
    assert(mirrors.empty());
    std::puts("PASS: placed sentry pull guard, corpse correction, state expiry, pose grace, 6 resident mappings, down/recover, pending, death, old sender, retries, save, handoff, ID reuse");
}
"""
run_check(cpp, "life-check-")
