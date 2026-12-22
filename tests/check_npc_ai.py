"""Offline Update 30 logic checks. Run python -B check_npc_ai.py. No game or network access."""
import os, subprocess, tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
src = root/'client-ng/src'
auth = (src/'sync/Authority.cpp').read_text(encoding='utf-8')
main = (src/'main.cpp').read_text(encoding='utf-8')
appearance = (src/'sync/Appearance.cpp').read_text(encoding='utf-8')
coop = (src/'sync/CoopSync.cpp').read_text(encoding='utf-8')
wire = (src/'network/NetworkClient.h').read_text(encoding='utf-8')
def block(s, marker):
    start = s.index(marker)
    i = s.index('{',start)
    depth=1
    while depth:
        i+=1
        depth += (s[i]=='{')-(s[i]=='}')
    return s[start:i+1]
graph = (src/'sync/GraphOverride.cpp').read_text(encoding='utf-8')
assert 'DetachMirrorChannels' not in main+graph and 's.measured' not in graph
assert '"player.placeatme %X 1", g_spawnBase' not in main
assert '"%X.placeatme %X 1", marker->GetFormID(), g_spawnBase' in main
cpp = r'''
#include <algorithm>
#include <atomic>
#include <vector>
#include <deque>
#include <cstdio>
#include <chrono>
#include <unordered_map>
#include <unordered_set>
#include <string>
#include <cassert>
#include <cmath>
#include <cstring>
using namespace std::chrono;
namespace RE {
enum class ACTOR_VALUE_MODIFIER{kDamage};
struct NiPoint3 { float x=0,y=0,z=0; float GetDistance(NiPoint3 v){return std::abs(x-v.x);} };
struct Actor;
struct Handle { Actor* ptr=nullptr; struct Ref{Actor* ptr;Actor* get(){return ptr;} Actor* operator->()const{return ptr;} operator Actor*()const{return ptr;}};Ref get(){return {ptr};} Actor* operator->()const{return ptr;} operator Actor*() const{return ptr;} };
struct ObjectRefHandle {
    unsigned key;
    static inline unsigned next = 0;
    static inline std::unordered_map<unsigned,Actor*> live;
    Handle::Ref get() const {auto i=live.find(key);return {i==live.end()?nullptr:i->second};}
};
struct Actor {
    unsigned id; float x; bool hostile=true, combat=false, loaded=true, dead=false;
    Handle currentCombatTarget;
    float damage=0;
    float hp=100;
    void RestoreActorValue(int,float change){hp+=change;}
    bool disabled=false,deleted=false;
    Actor* base=nullptr;
    Actor* GetObjectReference(){return base;}
    Actor* GetParentCell(){return this;}
    bool IsDeleted(){return deleted;}
    unsigned handle=0;
    ObjectRefHandle GetHandle(){
        if(!handle)handle=++ObjectRefHandle::next;
        ObjectRefHandle::live[handle]=this;
        return {handle};
    }
    void Disable(){disabled=true;}
    void SetWantsDelete(bool){}
    void MarkAsDeleted(){deleted=true;}
    void ModActorValue(ACTOR_VALUE_MODIFIER,int,float change){hp+=change;}
    float GetActorValue(int){return hp;}
    void KillImpl(Actor*,float,bool,bool){dead=true;}
    const char* GetDisplayFullName(){return "test";}
    unsigned GetFormID() const {return id;}
    NiPoint3 GetPosition() const {return {x};}
    bool IsDead(bool){return dead;}
    bool IsInCombat(){return combat;}
    bool IsDisabled(){return disabled;}
    bool Get3D(){return loaded;}
    bool GetHostileToActor(Actor* p){return p->hostile;}
    template<class T> T* As(){return this;}
    void SetBaseActorValue(int,float v){damage=v;}
};
using TESObjectREFR=Actor;
enum class BSEventNotifyControl{kContinue,passed};
struct HitData{enum class Flag{kExplosion};struct Flags{bool blast;bool all(Flag){return blast;}}flags;float healthDamage;};
Actor pl{20,1000}, b{5,300}, c{7,400}, n{99,0};
struct PlayerCharacter { static Actor* GetSingleton(){return &pl;} };
namespace BSContainer {enum class ForEachResult{kContinue};}
struct TES {
    std::vector<Actor*> refs;
    static TES* GetSingleton(){static TES tes;return &tes;}
    template<class F> void ForEachReferenceInRange(NiPoint3 p,float radius,F func){
        for(auto* a:refs)if(p.GetDistance(a->GetPosition())<=radius)func(a);
    }
};
struct TESForm {static Actor* GetFormByID(unsigned id){
    for(auto* a:TES::GetSingleton()->refs)if(a->id==id)return a;
    return id==5?&b:id==7?&c:id==99?&n:nullptr;
}};
struct ActorValue {int stat=1; int* attackDamageMult=&stat; static ActorValue* GetSingleton(){static ActorValue v;return &v;}};
struct ProcessLists { std::vector<Handle> highActorHandles{{&n}}; static ProcessLists* GetSingleton(){static ProcessLists l;return &l;}};
std::string command;
struct Console {static void ExecuteCommand(const char* cmd){command=cmd;}};
}
namespace REX {template<class... T> void INFO(T...){}}
namespace REX {template<class... T> void WARN(T...){}}
auto aggroNow=steady_clock::now();
namespace GraphOverride {
void SetMirror(unsigned,bool){}
using Holder=RE::Actor;
Holder* HolderOf(RE::Actor* a){return a;}
''' + block(graph,'struct NpcSlot') + r''';
NpcSlot g_npcSlots[3];
''' + block(graph,'void SetMirrorSpeed(') + block(graph,'void ClearMirrorSpeed(') + r'''
}
void FreeMarker(unsigned){}
bool g_bodyTrace=false;
std::unordered_map<unsigned,unsigned> g_bodies{{5,5},{7,7}},g_npcAnim;
std::unordered_map<unsigned,RE::ObjectRefHandle> g_drivenRefs;
std::unordered_map<unsigned,float> g_npcDamageMult;
std::unordered_map<unsigned,steady_clock::time_point> g_drivenArmedAt;
namespace Authority {
unsigned me=8;
unsigned HostId(){return 8;} unsigned MyId(){return me;}
unsigned localSpace=1;
unsigned LocalSpace(){return localSpace;}
unsigned SpaceOf(const RE::Actor*){return 1;}
''' + auth[auth.index('struct PlayerArea'):auth.index('uint32_t SpaceOf')].rsplit('}',1)[0] + '\n'.join(block(auth,m) for m in ['uint32_t OwnerOf(', 'bool IOwnArea(']) + r'''
bool IOwn(RE::Actor* a){return IOwnArea(a);}
}
namespace Damage { void ReleaseNpcMirror(unsigned); }
namespace Coop=Damage;
namespace NpcLife {RE::Actor* paused=nullptr;void Release(unsigned){paused=nullptr;} bool Paused(RE::Actor* a){return a&&a==paused;}}
namespace Network {struct NpcStateMsg { unsigned flags=0; }; constexpr unsigned kNpcCompanion=1;}
''' + block(main,'static bool PreferOtherNpcState(')+r'''
''' + '\n'.join(block(main,'static void '+fn+'(').replace('std::chrono::steady_clock::now()', 'aggroNow') if fn=='ShareAggro' else block(main,'static void '+fn+'(') for fn in ['ResumeFight','ReleaseDriven','ShareAggro']) + r'''
#include <algorithm>
using Clock=steady_clock;
''' + coop[coop.index('constexpr auto kOutfitPeriod'):coop.index('Clock::time_point g_joinOutfitRetry')] + block(coop,'static bool WaitForFirstOutfit(')+r'''
namespace AimHook{void Forget(RE::Actor*){}}
namespace Bodies {
std::unordered_set<unsigned> g_beforeSpawn;
RE::NiPoint3 g_spawnOrigin;
''' + block(main,'static bool PositionBodyMarker(')+r'''
''' + block(main,'static void RememberExistingBodies(')+r'''
std::unordered_set<unsigned> g_dummies;
''' + main[main.index('static std::deque<std::pair<uint32_t, RE::ObjectRefHandle>> g_despawned;'):main.index('    // Find an unclaimed actor')] + r'''
bool g_spawnPending=false;
unsigned g_spawnFor=0;
''' + block(main,'static void EndBodySpawn(')+r'''
Clock::time_point g_spawnAt;
constexpr unsigned kDummyBase=1,kBodyBaseMale=2,kBodyBaseFemale=3;
'''+'\n'.join(block(main[main.rindex(m):],m).replace('NiPoint3* center)', 'NiPoint3* center=nullptr)') for m in ['static RE::Actor* FindNearbyActor(', 'static std::unordered_set<uint32_t> ClaimedFormIds()', 'static void DespawnBody(', 'static void SweepOrphanBodies()'])+r'''
}
namespace Damage {
#pragma pack(push,1)
'''+';\n'.join(block(wire,'struct '+k+' {') for k in ['CoopPlayerDamageMsg','CoopNpcAnimMsg','CoopQuestStageMsg'])+r''';
#pragma pack(pop)
struct NetworkClient{
    static NetworkClient& GetInstance(){static NetworkClient net;return net;}
    unsigned GetPlayerId(){return 8;}
};
int* HealthAV(){static int hp;return &hp;}
namespace Wars{bool Mode(){return false;}bool Live(){return false;}namespace Teams{bool Friendly(unsigned){return false;}}}
namespace Downed{bool HoldsDeath(){return false;}}
struct {bool friendlyFire=false;} g_settings;
struct {int applied=0;} g_stats;
std::atomic<int64_t> g_loadedAtMs{0};
namespace DynamicActors{constexpr unsigned kRuntimeIdStart=0xff000000; RE::Actor* ResolveNpc(unsigned,unsigned id){return id==0x1800b1?&RE::n:nullptr;}}
namespace GraphOverride{
    int calls=0;bool accepted=false;
    bool SendEvent(RE::Actor*,const char*){++calls;return accepted;}
    bool IsNpcIdleEvent(const char*){return false;}
}
auto& GetBodies(){return g_bodies;}
template<class T>T* LookupForm(unsigned fid){return RE::TESForm::GetFormByID(fid);}
''' + coop[coop.index('constexpr uint32_t kNpcCauseMin'):coop.index(';',coop.index('constexpr uint32_t kNpcCauseMin'))+1]+block(coop,'struct NpcOwner {')+r''';
std::unordered_map<unsigned,NpcOwner> g_npcOwners;
std::unordered_map<unsigned,Clock::time_point> g_ourHitAt;
std::unordered_map<unsigned,std::pair<Clock::time_point,int>> g_deathReported;
void ForgetNpcEquipment(uint32_t) {}
''' + block(coop,'void ReleaseNpcMirror(')+r'''
''' + '\n'.join(block(coop,k) for k in ['bool IsMirroredNpc(', 'void OnPlayerDamage(', 'void OnNpcAnim('])+r'''
bool stale(unsigned ms){
    g_npcOwners[99]={5,99,Clock::now()-milliseconds(ms)};
    return IsMirroredNpc(99);
}
RE::BSEventNotifyControl filter(bool self,bool blast){
    auto cause=&RE::n;
    auto target=self?&RE::pl:&RE::b;
    constexpr unsigned kPlayerRefId=20;
    struct {bool usesHitData;RE::HitData hitData;} e{true,{{blast},7.f}};
    if(self){
''' + block(coop[coop.index('// A copy of another player'):],'if (auto* pl = RE::PlayerCharacter::GetSingleton(); target == pl && cause && cause != pl &&')+r'''
    }else{
''' + next(line for line in coop.splitlines() if 'if (cause->GetFormID() != kPlayerRefId && IsMirroredNpc(' in line)+r'''
    }
    return RE::BSEventNotifyControl::passed;
}
}
namespace Appearance {
struct Look {unsigned raw;unsigned GetFormID(){return raw;}};
struct BodyBase{bool built=false;unsigned formId=0;};
std::unordered_map<unsigned,BodyBase> g_bases;
std::unordered_map<unsigned,Look> g_looks;
std::unordered_map<unsigned,bool> g_respawn;
Look* BuildBase(Look& v){return &v;}
void receive(unsigned playerId,Look look){
    auto it=g_looks.find(playerId);
    if(it!=g_looks.end()&&it->second.raw==look.raw)return;
''' + appearance[appearance.index('const bool hadOne = it != g_looks'):appearance.index('REX::INFO("[Appearance] received appearance')] + '''
}
''' + block(appearance,'uint32_t GetBodyBase(')+block(appearance,'bool TakeRespawnRequest(')+'''
}
bool rebuild(unsigned pid,unsigned assigned){
    std::unordered_map<unsigned,unsigned> g_bodyBase{{pid,assigned}};
    auto want=Appearance::GetBodyBase(pid);
    return '''+main.split('else if (Appearance::TakeRespawnRequest(pid)')[1].split(') restyle.push_back')[0].join(['Appearance::TakeRespawnRequest(pid)',';'])+'''
}
void beginSpawn(unsigned pid,unsigned g_spawnBase){
    using Bodies::RememberExistingBodies;
''' + main[main.index('Appearance::TakeRespawnRequest(pid);'):main.index('RememberExistingBodies(g_spawnBase);')+len('RememberExistingBodies(g_spawnBase);')]+r'''
}
namespace Quest {
using Clock=std::chrono::steady_clock;
namespace RE {
using Console=::RE::Console;
struct TESQuest {unsigned id;uint16_t currentStage;unsigned GetFormID(){return id;}std::string formEditorID;bool SetStage(uint16_t s){currentStage=s;return true;}};
struct TESDataHandler {
    std::vector<TESQuest*> items;
    static TESDataHandler* GetSingleton(){static TESDataHandler dh;return &dh;}
    template<class T> auto& GetFormArray(){return items;}
};
}
struct {bool questCatchUp=false;}g_settings;
struct {unsigned trackedQuests,questStagesApplied,applied;}g_stats;
struct Check {unsigned quest;uint16_t stage;Clock::time_point at;};
std::vector<Check> g_pendingQuestCheck;
std::unordered_map<unsigned,uint16_t> g_questStages;
bool g_questBaseline=false,g_snapshotRequested=false;
''' + block(coop,'struct QuestContext {') + r''' g_questRun;
bool IsTrackedQuest(RE::TESQuest*){return true;}
bool hostFlag=true;
bool IsHost(){return hostFlag;}
using CoopQuestStageMsg=Damage::CoopQuestStageMsg;
std::unordered_map<unsigned,std::unordered_set<uint16_t>> g_stagesDone,g_stagesApplying;
bool StageDone(unsigned id,uint16_t s){return g_stagesDone[id].contains(s);}
template<class T>T* LookupForm(unsigned id){for(auto q:RE::TESDataHandler::GetSingleton()->items)if(q->id==id)return q;return nullptr;}
bool SendsQuestProgress(bool host){return host;}
enum class MessageType{CoopQuestSnapshotReq};
struct CoopQuestSnapshotReqMsg{};
void Send(MessageType,CoopQuestSnapshotReqMsg){}
int sent=0,forwarded=0;
bool SendQuestStage(unsigned,uint16_t stage,bool,bool){if(!stage)++sent;else ++forwarded;return true;}
''' + block(coop,'bool IsLocalCompanionStage(')+block(coop,'bool IsLocalRelayStage(')+block(coop,'bool IsLocalTransitionStage(')+block(coop,'bool IsLocalQuestStage(')+block(coop,'void PollQuests()')+block(coop[coop.rindex('bool ApplyQuestStage('):],'bool ApplyQuestStage(')+r'''
bool receive(uint16_t current,uint16_t incoming){
    hostFlag=false;
    RE::TESQuest q{42,current};
    auto& items=RE::TESDataHandler::GetSingleton()->items;
    items={&q};
    bool changed=ApplyQuestStage({8,42,incoming,0,0});
    items.clear();
    return q.currentStage==(changed?incoming:current)&&changed==(incoming>current);
}
int reset(){
    std::vector<RE::TESQuest> qs(104);
    unsigned i=0;
    for(auto& q:qs){q={++i,10};RE::TESDataHandler::GetSingleton()->items.push_back(&q);}
    PollQuests();PollQuests();
    if(sent)return -1;
    for(auto& q:qs)q.currentStage=0;
    PollQuests();
    qs.front().currentStage=20;
    PollQuests();
    RE::TESDataHandler::GetSingleton()->items.clear();
    return sent;
}
}
using namespace Authority;
using namespace RE;
int total=0;
void check(const char* name,bool ok){printf("%s %s\n",ok?"PASS":"FAIL",name);if(!ok) std::exit(2);++total;}
void setup(bool paused,float bpos=0,float cpos=0){
    g_players={{8,1,{0},8000,paused},{5,1,{bpos},8000},{7,1,{cpos},8000}};
}
bool simulate(unsigned self, float bpos,float cpos){
    me=self;setup(true,bpos,cpos);IOwnArea(&n);
    setup(true);return IOwnArea(&n);
}
bool restart(int age){
    command.clear();g_drivenArmedAt.clear();if(age>=0)g_drivenArmedAt[99]=steady_clock::now()-seconds(age);
    g_drivenRefs[99]=n.GetHandle();g_npcDamageMult[99]=1;ReleaseDriven(99);g_drivenRefs.erase(99);return command.find(".startcombat ")!=std::string::npos;
}
int main(){
    setup(false);me=8;
    Damage::g_npcOwners[99]={5,99,Clock::now()};
    Damage::g_ourHitAt[99]=Clock::now();Damage::g_deathReported[99]={Clock::now(),1};
    g_drivenRefs[99]=n.GetHandle();g_npcDamageMult[99]=1;g_drivenArmedAt[99]=Clock::now();
    NpcLife::paused=&n;command.clear();ReleaseDriven(99,true);
    check("held death gap clears all hit routing", !Damage::g_npcOwners.contains(99) &&
          !Damage::g_ourHitAt.contains(99) && !Damage::g_deathReported.contains(99));
    check("held death gap releases AI without restarting combat", NpcLife::paused==&n &&
          !g_drivenArmedAt.contains(99) && !g_npcDamageMult.contains(99) && n.damage==1 &&
          command=="63.evp");
    n.damage=0;NpcLife::paused=nullptr;
    Damage::g_npcOwners[99]={5,99,Clock::now()};
    Actor retired{99,0};
    g_drivenRefs[99]=retired.GetHandle();g_npcDamageMult[99]=77;
    command.clear();ReleaseDriven(99);
    check("reused NPC id: no AI command or damage restore on replacement",command.empty() && n.damage==0 && !g_npcDamageMult.contains(99));
    Damage::g_npcOwners[99]={5,99,Clock::now()};
    g_drivenRefs[99]=n.GetHandle();
    ReleaseDriven(99);g_drivenRefs.erase(99);
    check("handoff: local authority clears stale mirror flag",IOwnArea(&n)&&!Damage::IsMirroredNpc(99));
    pl.hp=93;
    check("handoff: damage retained",Damage::filter(true,false)==BSEventNotifyControl::passed&&pl.hp==93);
    check("handoff: forwarding allowed",Damage::filter(false,false)==BSEventNotifyControl::passed);
    Damage::stale(0);
    check("active mirror still refunds duplicate",Damage::filter(true,false)==BSEventNotifyControl::kContinue&&pl.hp==100);
    check("active mirror blocks duplicate forwarding",Damage::filter(false,false)==BSEventNotifyControl::kContinue);
    pl.hp=93;
    check("blast bypasses local refund",Damage::filter(true,true)==BSEventNotifyControl::passed&&pl.hp==93);
    check("mirror hit filter still active at 1.9 s",Damage::stale(1900));
    check("mirror hit filter inactive at 2 s",!Damage::stale(2000));
    NpcLife::paused=&n;
    check("late attack from downed mirror filtered even without live hit route",Damage::filter(false,false)==BSEventNotifyControl::kContinue);
    NpcLife::paused=nullptr;
    check("expired: damage retained",Damage::filter(true,false)==BSEventNotifyControl::passed&&pl.hp==93);
    check("expired: forwarding filter cleared",Damage::filter(false,false)==BSEventNotifyControl::passed);
    pl.hp=100;
    setup(true);me=8;
    std::unordered_map<uint64_t,Network::NpcStateMsg> states;
    states[(7ull<<32)|99]={};
    check("no newer state: retain single source",!PreferOtherNpcState(&n,99,7,states));
    states[(5ull<<32)|99]={};
    check("overlap: only elected guest drives NPC",PreferOtherNpcState(&n,99,7,states)&&!PreferOtherNpcState(&n,99,5,states));
    states[(5ull<<32)|99].flags=Network::kNpcCompanion;
    check("companion copy cannot displace static NPC",!PreferOtherNpcState(&n,99,7,states));
    Damage::CoopNpcAnimMsg animation{5,0x1800b1,"meleeattackLeftStart"};
    Damage::CoopPlayerDamageMsg hit{5,8,6.7f,0x1800b1};
    Damage::stale(0);
    animation.senderId=7;Damage::OnNpcAnim(animation);
    check("previous owner's animation ignored",Damage::GraphOverride::calls==0);
    animation.senderId=5;
    Damage::OnNpcAnim(animation);
    check("rejected graph event attempted once",Damage::GraphOverride::calls==1&&pl.hp==100);
    Damage::OnPlayerDamage(hit);
    check("damage independent of rejected animation",std::abs(pl.hp-93.3f)<0.001f);
    pl.hp=100;
    hit.targetPlayerId=7;Damage::OnPlayerDamage(hit);
    check("observer ignores damage for another player",pl.hp==100);
    hit.targetPlayerId=8;n.loaded=false;Damage::OnPlayerDamage(hit);
    check("missing NPC 3D drops hit",pl.hp==100);
    n.loaded=true; n.dead=true; Damage::OnPlayerDamage(hit);
    check("locally dead NPC drops hit",pl.hp==100);
    n.dead=false; n.x=pl.x+12000;Damage::OnPlayerDamage(hit);
    check("distance 12000 drops hit",pl.hp==100);
    n.x=0;auto now=duration_cast<milliseconds>(Clock::now().time_since_epoch()).count();
    Damage::g_loadedAtMs=now-2900;Damage::OnPlayerDamage(hit);
    check("2.9 seconds after load: hit ignored",pl.hp==100);
    Damage::g_loadedAtMs=now-3100;Damage::OnPlayerDamage(hit);
    check("3.1 seconds after load: damage applied",pl.hp<100);
    pl.hp=100;
    check("no snapshot waits",WaitForFirstOutfit(true,false,true,milliseconds(100)));
    check("snapshot pending waits",WaitForFirstOutfit(true,true,false,milliseconds(1499)));
    check("confirmed empty outfit ready",!WaitForFirstOutfit(true,true,true,milliseconds(10)));
    check("wait for legacy resend",WaitForFirstOutfit(true,false,false,milliseconds(1500)));
    check("no snapshot timeout",!WaitForFirstOutfit(true,false,false,milliseconds(6500)));
    check("equipment disabled shows immediately",!WaitForFirstOutfit(false,false,false,milliseconds(0)));
    Actor base{0xfff00002,0},old{0xff004346,pl.x},fresh{0xff0041d9,pl.x},normal{0xff004000,pl.x};
    old.base=fresh.base=&base;normal.base=&n;
    TES::GetSingleton()->refs={&old,&normal};
    {
        using namespace Bodies;
        Actor marker{0xff003333,pl.x},prior{0xff005555,pl.x+3500},spawn{0xff003334,pl.x+3500};
        prior.base=spawn.base=&base;
        g_spawnOrigin={prior.x};
        check("missing marker defers body",!PositionBodyMarker(nullptr,g_spawnOrigin));
        check("unmoved marker cannot spawn near local",!PositionBodyMarker(&marker,g_spawnOrigin));
        marker.x=prior.x;
        Authority::localSpace=2;
        check("marker in prior world relocates before spawning",!PositionBodyMarker(&marker,g_spawnOrigin)&&command.find(".moveto player")!=std::string::npos);
        Authority::localSpace=1;
        check("position confirmed at remote",PositionBodyMarker(&marker,g_spawnOrigin));
        TES::GetSingleton()->refs.push_back(&prior);
        beginSpawn(9,base.id);
        TES::GetSingleton()->refs.push_back(&spawn);
        check("distant lookup excludes prior and local",FindNearbyActor(base.id,g_beforeSpawn,&g_spawnOrigin)==&spawn);
        TES::GetSingleton()->refs.resize(2);
        g_spawnOrigin=pl.GetPosition();
    }
    beginSpawn(9,base.id);
    TES::GetSingleton()->refs.push_back(&fresh);
    check("spawn excludes older high FormID",Bodies::FindNearbyActor(base.id,Bodies::g_beforeSpawn)==&fresh);
    Bodies::g_spawnPending=true;Bodies::g_spawnFor=9;
    {
        using namespace Bodies;
        std::unordered_map<unsigned,bool> remotes;
        auto IsNearLocalPlayer=[](bool near,int){return near;};
        struct Range {static int BodyDespawn(){return 1;}};
        Actor abandoned{0xff004498,pl.x};abandoned.base=&base;
        TES::GetSingleton()->refs.push_back(&abandoned);
        auto* actor=&abandoned;
''' + block(main,'if (actor && (!remotes.contains(g_spawnFor)')+r'''
        check("remote left during spawn: unbound result removed",abandoned.deleted&&!fresh.deleted&&!old.deleted);
        TES::GetSingleton()->refs.pop_back();
        EndBodySpawn();
        check("disconnect unblocks sweep",!g_spawnPending&&!g_spawnFor&&g_beforeSpawn.empty());
    }
    Bodies::DespawnBody(old.id);
    check("normal rebuild excludes deleted old model",old.disabled&&old.deleted&&Bodies::FindNearbyActor(base.id,{})==&fresh);
    {
        using namespace Bodies;
        auto& refs=TES::GetSingleton()->refs;
        const auto previous=refs;
        for(unsigned id:{0xff000f7eu,0xff005794u,0xff005782u,0xff00577au}){
            Actor removed{id,pl.x},replacement{id,pl.x};
            removed.base=replacement.base=&base;
            refs={&removed};
            DespawnBody(id);
            removed.disabled=removed.deleted=false; // delayed removal
            check("retiring instance still excluded",!FindNearbyActor(base.id,{}));
            refs.clear();
            RememberExistingBodies(base.id);
            refs={&replacement};
            check("same FormID, new instance accepted",FindNearbyActor(base.id,g_beforeSpawn)==&replacement);
            g_bodies[10]=id;
            check("claimed replacement excluded",!FindNearbyActor(base.id,ClaimedFormIds()));
            g_bodies.erase(10);
            RememberExistingBodies(base.id);
            check("pre-existing replacement excluded",!FindNearbyActor(base.id,g_beforeSpawn));
            ObjectRefHandle::live.erase(removed.handle);
            removed.handle=0;
            refs={&removed}; // even storage can be reused after the handle expires
            check("expired handle does not block reused storage",FindNearbyActor(base.id,{})==&removed);
            removed.disabled=true;
            check("disabled replacement excluded",!FindNearbyActor(base.id,{}));
            removed.disabled=false;removed.deleted=true;
            check("deleted replacement excluded",!FindNearbyActor(base.id,{}));
        }
        refs=previous;
        EndBodySpawn();
    }
    Actor late{0xff004400,pl.x+801};late.base=&base;
    TES::GetSingleton()->refs.push_back(&late);g_bodies[9]=fresh.id;
    check("late copy outside 800 not found",!Bodies::FindNearbyActor(base.id,Bodies::ClaimedFormIds()));
    Bodies::g_spawnAt=Clock::now();Bodies::SweepOrphanBodies();
    g_bodies.erase(9); // isolate combat fixtures from the model test
    Appearance::receive(9,{101});
    Appearance::receive(9,{101});
    check("same appearance no duplicate rebuild",!rebuild(9,101));
    Appearance::receive(9,{102});
    auto latest=Appearance::GetBodyBase(9);
    beginSpawn(9,latest);
    check("current spawn consumes stale request",!rebuild(9,latest));
    check("request consumed once",!rebuild(9,latest));
    Appearance::receive(9,{103});
    check("real appearance change still triggers rebuild",rebuild(9,latest));
    check("host unload: suppress 104 zero broadcasts",Quest::reset()==0);
    check("normal quest progress still broadcast",Quest::forwarded==1);
    check("guest ignores stage 0 after 10",Quest::receive(10,0));
    check("guest ignores stage 0 at 0",Quest::receive(0,0));
    check("guest applies forward stage",Quest::receive(10,20));
    check("missing quest skipped",!Quest::ApplyQuestStage({8,42,30,0,0}));
    setup(false);check("host 8 wins over lower IDs",IOwnArea(&n));
    setup(true);check("pause: guest 5 takes over",!IOwnArea(&n)&&OwnerOf(1,n.GetPosition())==5);
    setup(false);check("host returns after grace",IOwnArea(&n));
    check("same history: exactly one guest",simulate(5,0,0)&&!simulate(7,0,0));
    check("different histories: no double owner",simulate(5,0,9000)&&!simulate(7,9000,0));
    check("different histories: no zero owners",simulate(5,9000,0)&&!simulate(7,0,9000));
    setup(true,7600,7300);check("outer ring elects one guest",OwnerOf(1,{0})==5);
    setup(true,7600,100);check("inner coverage wins",OwnerOf(1,{0})==7);
    check("different world excluded",OwnerOf(2,{0})==0);
    setup(false);me=8;check("host reclaims after split",IOwnArea(&n));
    check("recent flag: nearest hostile",restart(1)&&command=="63.startcombat 5");
    check("damage restored on normal release",n.damage==1);
    check("no flag: no explicit restart",!restart(-1));
    check("expired flag: no explicit restart",!restart(6));
    n.combat=true;check("combat without target: restart",restart(1));
    n.currentCombatTarget.ptr=&pl;check("valid target preserved",!restart(1));
    n.currentCombatTarget.ptr=nullptr;
    b.dead=true;check("dead body excluded",restart(1)&&command=="63.startcombat 7");b.dead=false;
    n.combat=false;b.hostile=c.hostile=pl.hostile=false;
    check("neutral: no forced combat",!restart(1));
    pl.hostile=true;pl.x=4000;check("4000 boundary excluded",!restart(1));
    pl.x=3999;check("3999 included",restart(1));
    pl.x=1000;b.hostile=c.hostile=true;
    command.clear(); ShareAggro();check("idle: ShareAggro does not initiate",command.empty());
    n.combat=true; n.currentCombatTarget.ptr=&pl;
    GraphOverride::SetMirrorSpeed(&n,70);
    GraphOverride::SetMirrorSpeed(&b,30);
    ReleaseDriven(n.id);
    check("release clears only returning actor",!GraphOverride::g_npcSlots[0].holder && GraphOverride::g_npcSlots[1].holder==&b);
    command.clear();aggroNow+=seconds(1); ShareAggro();
    check("active: ShareAggro can switch",!command.empty());
    command.clear();
    for(int i=0;i<9;++i){aggroNow+=seconds(4);ShareAggro();}
    check("stable target no repeated startcombat",command.empty());
    n.currentCombatTarget.ptr=&normal;aggroNow+=seconds(1);ShareAggro();
    check("companion target preserved",command.empty());
    n.currentCombatTarget.ptr=&pl;b.dead=true;aggroNow+=seconds(1);ShareAggro();
    check("skip nearest dead body",command=="63.startcombat 7");
    b.dead=false;command.clear();aggroNow+=seconds(1);ShareAggro();
    check("cooldown survives candidate change",command.empty());
    aggroNow+=seconds(4);ShareAggro();
    check("nearest hostile independent of iteration",command=="63.startcombat 5");
    g_bodies[9]=fresh.id;
    std::this_thread::sleep_until(Bodies::g_spawnAt+milliseconds(5200));
    Bodies::SweepOrphanBodies();
    check("orphan still present inside 8 s grace",!late.deleted);
    std::this_thread::sleep_until(Bodies::g_spawnAt+milliseconds(8100));
    Bodies::SweepOrphanBodies();
    check("sweep removes orphan only",late.deleted&&!fresh.deleted&&!normal.deleted);
    printf("%d checks\n",total);
}
'''
if not __debug__: raise RuntimeError("Run without -O")
if 'VCToolsInstallDir' in os.environ:
    vc=Path(os.environ['VCToolsInstallDir'])
else:
    vswhere=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    vs=subprocess.check_output([vswhere,'-latest','-products','*','-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64','-property','installationPath'],text=True).strip()
    vc=max((Path(vs)/'VC/Tools/MSVC').glob('14.*'),key=lambda p:tuple(map(int,p.name.split('.'))))
sdk=Path(os.environ['ProgramFiles(x86)'])/'Windows Kits/10'
ver=max((p.name for p in (sdk/'Include').glob('10.*') if (sdk/'Lib'/p.name/'um/x64/kernel32.lib').is_file()),key=lambda v:tuple(map(int,v.split('.'))))
with tempfile.TemporaryDirectory(prefix='npc-check-',dir=root) as td:
    work=Path(td).resolve()
    assert work.parent==root and not work.is_symlink()
    env=dict(os.environ,TEMP=td,TMP=td,INCLUDE=';'.join(map(str,[vc/'include',*(sdk/'Include'/ver/k for k in ['ucrt','um','shared'])])),LIB=';'.join(map(str,[vc/'lib/x64',*(sdk/'Lib'/ver/k/'x64' for k in ['ucrt','um'])])))
    (work/'test.cpp').write_text('#include <thread>\n'+cpp,encoding='utf-8')
    def run(*args):
        subprocess.run(args,cwd=work,env=env,check=True)
    try:
        run(vc/'bin/Hostx64/x64/cl.exe','/nologo','/std:c++20','/EHsc','/utf-8','/MT','test.cpp','/link','/incremental:no')
        run(work/'test.exe')
    finally:
        print('Rebuildable temporary files:',work,[(p.name,p.stat().st_size) for p in work.iterdir()])
