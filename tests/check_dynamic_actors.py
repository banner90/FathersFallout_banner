"""Exercise DynamicActors.cpp placement and cleanup against a fake form table and weak handles."""
from pathlib import Path
from msvc_check import run_check

root = Path(__file__).resolve().parents[1] / 'client-ng/src'
src = (root / 'sync/DynamicActors.cpp').read_text(encoding='utf-8')
network = (root / 'network/NetworkClient.cpp').read_text(encoding='utf-8')
header = (root / 'network/NetworkClient.h').read_text(encoding='utf-8')
main = (root / 'main.cpp').read_text(encoding='utf-8')
workshop = (root / 'sync/Workshop.cpp').read_text(encoding='utf-8')
assert 'DynamicActors::CaptureForSave();' in main
assert main.index("DynamicActors::FinishRestore();") < main.index("static bool s_sentAppearance = false;")
assert 'DynamicActors::OnSave(a_intfc);' in workshop and 'DynamicActors::OnRevert();' in workshop
assert 'DynamicActors::OnLoadRecord(a_intfc, version, length);' in workshop
state = header[header.index('constexpr uint8_t kNpcWeaponDrawn'):header.index('\n};', header.index('struct NpcStateMsg {'))+3]
lookup = network[network.index('bool NetworkClient::TryGetRemoteNpc('):
                 network.index('std::unordered_map<uint64_t, NpcStateMsg> NetworkClient::GetRemoteNpcs()')]


src = src.replace("using Clock = std::chrono::steady_clock;", "using Clock = TestClock;")


def section(start, stop):
    i = src.index(start)
    return src[i:src.index(stop, i)]


cpp = r"""
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <vector>
struct TestClock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{std::chrono::seconds(100)};
    static time_point now(){return t;}
};
namespace RE {
struct NiPoint3 { float x=0,y=0,z=0; };
enum class ENUM_FORM_ID { kNPC_, kLVLN };
struct TESForm {
    static inline std::unordered_map<uint32_t,TESForm*> forms;
    static TESForm* GetFormByID(uint32_t id) { auto f=forms.find(id); return f==forms.end()?nullptr:f->second; }
    uint32_t id;
    ENUM_FORM_ID kind;
    TESForm(uint32_t i, ENUM_FORM_ID type=ENUM_FORM_ID::kNPC_):id(i),kind(type){forms[id]=this;}
    virtual ~TESForm() { if(GetFormByID(id)==this) forms.erase(id); }
    uint32_t GetFormID() const {return id;}
    bool Is(ENUM_FORM_ID k) const {return k==kind;}
    template<class T> T* As(){return dynamic_cast<T*>(this);}
};
struct TESNPC : TESForm {
    using TESForm::TESForm;
    TESForm* baseTemplateForm=nullptr;
    TESNPC* face=this;
    TESNPC* GetRootFaceNPC() {return face;}
    bool IsFemale() {return false;}
    bool IsPreset() {return false;}
};
struct Entry { TESForm* form; };
struct TESLevCharacter : TESForm {
    using TESForm::TESForm;
    Entry* leveledLists=nullptr;
    Entry** scriptAddedLists=nullptr;
    int baseListCount=0,scriptListCount=0;
};
struct Actor;
using TESObjectREFR = Actor;
struct TESFaction : TESForm {using TESForm::TESForm;};
struct BGSKeyword : TESForm {using TESForm::TESForm;};
struct ObjectRefHandle {
    std::weak_ptr<Actor> weak;
    auto get() const {return weak.lock();}
    explicit operator bool() const {return !weak.expired();}
};
struct Actor : TESForm, std::enable_shared_from_this<Actor> {
    TESNPC* base;
    NiPoint3 pos{};
    bool deleted=false,disabled=false,touched=false;
    Actor(uint32_t id,TESNPC* source):TESForm(id),base(source){}
    ObjectRefHandle GetHandle() {return {weak_from_this()};}
    TESNPC* GetNPC() {return base;}
    TESForm* GetObjectReference() {return base;}
    TESForm* GetTemplateActorBase() {return nullptr;}
    bool IsDeleted() {return deleted;}
    bool IsDisabled() {return disabled;}
    void Disable() {disabled=touched=true;}
    void Enable(bool) {disabled=false;touched=true;}
    void SetWantsDelete(bool) {touched=true;}
    void MarkAsDeleted() {deleted=touched=true;}
    void InitiateDoNothingPackage() {touched=true;}
    void StopCombat() {touched=true;}
    void SetPosition(NiPoint3 p,bool) {pos=p;touched=true;}
    void SetHeading(float) {touched=true;}
    NiPoint3 GetPosition() {return pos;}
    float GetHeading() {return 0;}
    bool workshop=false;
    uint32_t space=60;
    Actor* GetLinkedRef(BGSKeyword*) {return workshop ? this : nullptr;}
    bool companion=false;
    bool IsInFaction(TESFaction*) {return companion;}
};
struct Console {static inline int commands=0;static void ExecuteCommand(const char*){++commands;}};
}
namespace REX {
template<class... T> void INFO(T...) {}
template<class... T> void WARN(T...) {}
}
namespace Range {float Loaded() {return 1000.f;}}
namespace Explosions {bool loading=false; bool Transitioning(){return loading;}}
namespace Authority {
bool ours=true,known=true;
uint32_t LocalSpace(){return 60;}
uint32_t SpaceOf(RE::Actor* a){return a->space;}
bool IOwnArea(RE::Actor*) {return ours;}
bool HostAreaKnown() {return known;}
}
namespace Network {
""" + state + r"""
enum class MessageType { CoopDynamicActor };
struct CoopDynamicActorMsg {
    uint32_t hostRefId, spawnFormId;
    float x,y,z,angleZ;
};
std::vector<CoopDynamicActorMsg> sent;
struct NetworkClient {
    std::mutex m_remoteMutex;
    struct Peer {uint32_t cellId;};
    std::unordered_map<uint32_t,Peer> m_remotePlayers;
    std::unordered_map<uint64_t,std::chrono::steady_clock::time_point> m_npcLastSeen;
    std::unordered_map<uint64_t,NpcStateMsg> m_remoteNpcs;
    bool TryGetRemoteNpc(uint64_t,uint32_t,std::chrono::steady_clock::time_point,NpcStateMsg&);
    static NetworkClient& GetInstance() {static NetworkClient n;return n;}
    void SendPacket(MessageType, CoopDynamicActorMsg* msg, size_t) {sent.push_back(*msg);}
};
""" + lookup + r"""
}
uint32_t GetPlayerIdForBody(uint32_t) {return 0;}
constexpr uint32_t kRuntimeIdStart=0xff000000;
constexpr uint32_t kMirrorRecord='MIRR';
namespace F4SE {
struct SerializationInterface {
    mutable std::vector<unsigned char> bytes;
    bool WriteRecord(uint32_t type,uint32_t version,const void* data,uint32_t length) const {
        assert(type==kMirrorRecord && version==1);
        bytes.resize(length);
        std::memcpy(bytes.data(),data,length);
        return true;
    }
    uint32_t ReadRecordData(void* data,uint32_t length) const {
        if(length>bytes.size())return 0;
        std::memcpy(data,bytes.data(),length);
        return length;
    }
    uint32_t missing=0;
    std::optional<uint32_t> ResolveFormID(uint32_t id) const {
        if(id==missing)return std::nullopt;
        return id;
    }
};
}
RE::Actor* Player() {static RE::Actor player(0x14,nullptr);return &player;}
std::vector<RE::Actor*> nearby;
template<class F> void ForEachRuntimeActor(float,F fn) {for(auto* a:nearby) fn(a);}
int blocks=0;
bool vmReady=true;
bool BlockActivation(RE::Actor*){++blocks;return vmReady;}
RE::Actor* Resolve(uint32_t, uint32_t);
""" + section('using Clock =', 'RE::PlayerCharacter* Player()') + r"""
""" + section('float Dist2(', 'template <class F>') + section(
    'uint32_t SpawnFormFor(', 'bool BlockActivation(') + section(
    'bool ValidRow(', '\n    }\n\n    void HostAnnounce(') + section(
    'void HostAnnounce(', 'void BlockActivationOf(') + src[src.index(
    'RE::Actor* ResolveNpc('):].rsplit('\n}', 1)[0] + r"""
int main() {
    using namespace std::chrono_literals;
    constexpr uint32_t owner=39,remote=0xff003da2,local=0xff002fbc;
    const auto key=Key(owner,remote);
    RE::TESNPC expected(0x1c2691),other(0x123456),temp(0xff123456);
    // Area suppression must leave a legitimate runtime follower alone even
    // when another game runs that area. A normal unclaimed encounter is hidden.
    RE::TESFaction faction(0x23c01);
    RE::BGSKeyword workshopItem(0x54ba6);
    auto custom=std::make_shared<RE::Actor>(local+4,&expected);
    auto extraNpc=std::make_shared<RE::Actor>(local+5,&expected);
    custom->companion=true;
    nearby={custom.get(),extraNpc.get()};
    auto sweep=[](){ TestClock::t+=std::chrono::seconds(3);ClientTick(); };
    // A lower-numbered guest wins this spot while neither guest has the
    // host position. Neither is able to announce a replacement.
    Authority::known=false;
    HostAnnounce(extraNpc.get());
    assert(Network::sent.empty() && !IsOurAnnounced(extraNpc->id));
    Authority::ours=false;
    ClientTick();
    assert(!custom->touched && !extraNpc->touched && !SuppressedCount());
    Authority::known=true;sweep();
    assert(!custom->touched && extraNpc->disabled && SuppressedCount()==1);
    Authority::known=false;Explosions::loading=true;sweep();
    assert(extraNpc->disabled);
    Explosions::loading=false;sweep();
    assert(!extraNpc->disabled && !SuppressedCount() && !custom->touched);
    Authority::known=true;sweep();
    assert(extraNpc->disabled && SuppressedCount()==1);
    // Do not touch another actor that reused a hidden FF number.
    auto reusedNpc=std::make_shared<RE::Actor>(extraNpc->id,&expected);
    reusedNpc->disabled=true;
    nearby={custom.get(),reusedNpc.get()};
    Authority::known=false;sweep();
    assert(!reusedNpc->touched && !SuppressedCount());
    Authority::known=true;reusedNpc->disabled=false;sweep();
    assert(reusedNpc->disabled);
    Reset();
    assert(!reusedNpc->disabled);
    Authority::ours=true;
    nearby.clear();
    auto& net=Network::NetworkClient::GetInstance();
    auto receive=[&](bool dead=false, float hp=30.f, uint8_t flags=Network::kNpcLifeKnown){
        Network::NpcStateMsg msg{};
        msg.ownerId=owner;msg.formId=remote;msg.isDead=dead;msg.flags=flags;msg.health=hp;msg.x=321;
        net.m_remoteNpcs[key]=msg;
        net.m_npcLastSeen[key]=Clock::now();
    };
    // Receiving an announcement cannot by itself justify a placement. The state may
    // belong to a different player with the same FF id or to a previous placement.
    net.m_remotePlayers[owner]={60};
    auto announce=[&](){OnAnnounce(owner,remote,expected.id,0,0,0,0);};
    auto& commands=RE::Console::commands;
    auto skip=[&](){
        const auto n=commands;
        ClientTick();
        assert(!g_inFlight && commands==n && !Resolve(owner,remote));
    };
    announce(); skip();
    net.m_npcLastSeen[Key(owner+1,remote)]=Clock::now();
    net.m_remoteNpcs[Key(owner+1,remote)].health=100;
    skip();
    receive();net.m_npcLastSeen[key]=g_announced.at(key).lastSeen-1ms;skip();
    g_announced.at(key).lastSeen-=4s;
    net.m_npcLastSeen[key]=Clock::now()-2s;skip();
    receive();net.m_remotePlayers[owner]={12};skip();
    net.m_remotePlayers.erase(owner);skip();
    net.m_remotePlayers[owner]={60};
    Explosions::loading=true;skip();Explosions::loading=false;
    net.m_remoteNpcs[key].x=1200;skip();  // latest state outside loaded range
    receive(false,10,Network::kNpcLifeKnown|Network::kNpcLifePending);skip();
    receive(false,0);skip();
    receive(true,100,0);skip();  // legacy ambiguous death
    for(float hp:{-7.1f,-695.9f,100.f,-1.5f}){
        announce();receive(true,hp);skip();
        g_announced.at(key).lastSeen-=16s;skip();
        assert(!g_announced.contains(key));
    }
    // A fresh live/down packet lets a previously skipped key spawn again.
    announce();receive(true,100);skip();
    receive(false,0,Network::kNpcLifeKnown|Network::kNpcDown|Network::kNpcCompanion);
    ClientTick();assert(g_inFlight);
    OnGameLoaded();skip();
    assert(!g_announced.contains(key));
    Reset();
    auto place=[&]() {
        auto resident=std::make_shared<RE::Actor>(local+1,&expected);
        auto unrelated=std::make_shared<RE::Actor>(local+2,&other);
        nearby={resident.get()};
        announce();
        receive();
        ClientTick();
        assert(g_inFlight);
        auto a=std::make_shared<RE::Actor>(local,&expected);
        nearby.push_back(unrelated.get());
        nearby.push_back(a.get());
        g_flight.at-=1s;
        ClientTick();
        nearby.clear();
        assert(!unrelated->touched && !resident->touched);
        assert(Resolve(owner,remote)==a.get() && IsMirrorCopy(local) && a->pos.x==321);
        uint32_t id=0,form=0;
        assert(OwnerOf(local,id,form) && id==owner && form==remote);
        return a;
    };
    // Keep the hidden original while a live copy or its corpse is still
    // mapped. Recheck after expiry even if the host rejoined in another area.
    for(int scenario=0;scenario<3;++scenario) {
        auto mirrored=place();
        auto encounter=std::make_shared<RE::Actor>(local+8,&expected);
        nearby={encounter.get(),mirrored.get()};
        Authority::ours=false;sweep();
        assert(encounter->disabled && SuppressedCount()==1 && !mirrored->disabled);
        Authority::known=false;
        announce();receive(true,669.8f);sweep();
        assert(encounter->disabled && !mirrored->disabled && Resolve(owner,remote)==mirrored.get());
        if(scenario!=0) Authority::known=true;
        if(scenario==1) Authority::ours=true;
        sweep();
        assert(encounter->disabled);
        TestClock::t+=16s;ClientTick();
        assert(mirrored->deleted && !Resolve(owner,remote));
        assert(encounter->disabled==(scenario==2) && SuppressedCount()==(scenario==2));
        Authority::ours=Authority::known=true;
        nearby.clear();Reset();assert(!encounter->disabled);
    }
    for(int scenario=0; scenario<3; ++scenario) {
        auto old=place();
        if(scenario==1) old.reset(); // expired handle; other cases retain a valid old handle
        auto fresh=std::make_shared<RE::Actor>(local,&expected);
        uint32_t id=0,form=0;
        assert(!Resolve(owner,remote) && !OwnerOf(local,id,form) && !IsMirrorCopy(local));
        if(scenario==0) { g_announced.at(key).lastSeen-=16s; ClientTick(); }
        if(scenario==1) { OnGameLoaded(); assert(!MappedCount()); }
        Reset();
        assert(!fresh->touched && !fresh->deleted);
    }
    auto present=place();
    // The copy existed in combat. Death must not unbind the corpse from its inventory.
    const int beforeDeath=commands;
    announce();receive(true,-1.5f);
    ClientTick();
    assert(Resolve(owner,remote)==present.get() && !present->disabled && !present->deleted);
    assert(commands==beforeDeath);
    g_announced.at(key).lastSeen-=16s;
    ClientTick();
    assert(present->deleted && present->disabled && !Resolve(owner,remote));
    announce();receive(true,-1.5f);skip();  // expiry followed by the same corpse
    auto replacement=std::make_shared<RE::Actor>(local,&expected);
    assert(!IsMirrorCopy(local));
    announce();receive();
    ClientTick();assert(g_inFlight);
    g_flight.at-=1s;
    nearby={replacement.get()};
    OnGameLoaded();
    assert(!g_inFlight);
    skip();
    announce();receive();
    ClientTick(); // new snapshot includes the resident already in the loaded save
    g_flight.at-=1s;
    ClientTick();
    Reset();
    assert(!replacement->touched && !MappedCount());

    // A static companion is mirrored on a peer. Its copy can outlive the 15-second
    // announcement expiry and still appear enabled with the companion faction.
    RE::TESNPC base(0x2740e);
    constexpr uint32_t npc=0x2a8a7, mirror=0xff0042fa;
    auto original=std::make_shared<RE::Actor>(npc,&base);
    original->companion=true;
    auto copy=std::make_shared<RE::Actor>(mirror,&base);
    copy->companion=true;
    nearby.clear();
    OnAnnounce(69,npc,base.id,0,0,0,0);
    ClientTick();
    assert(g_inFlight && IsMirrorCopy(mirror) && !IsOurCompanion(copy.get()));
    nearby={copy.get()};
    g_flight.at-=1s;
    ClientTick();
    assert(Resolve(69,npc)==copy.get() && blocks==1);
    ConfirmCompanion(69,npc,copy.get());
    assert(blocks==1);
    auto noEcho=[&]() {
        if(IsOurCompanion(copy.get())) AnnounceCompanion(copy.get());
        else HostAnnounce(copy.get());
        assert(Network::sent.empty() && !IsOurAnnounced(mirror));
        assert(IsMirrorCopy(mirror) && !IsOurCompanion(copy.get()));
    };
    noEcho();
    AnnounceCompanion(copy.get()); // direct calls must also refuse a known copy
    assert(Network::sent.empty());
    g_announced.at(Key(69,npc)).lastSeen-=16s;
    ClientTick();
    assert(copy->deleted && !Resolve(69,npc));
    copy->disabled=false;
    ClientTick();
    noEcho();
    Reset();
    copy->deleted=false;  // same weak identity active again, even across a load
    OnGameLoaded();
    noEcho();

    // Neither a base nor a recycled number makes a local companion a copy.
    auto localMod=std::make_shared<RE::Actor>(mirror,&base);
    localMod->companion=true;
    assert(!IsMirrorCopy(mirror) && IsOurCompanion(localMod.get()));
    assert(IsOurCompanion(original.get()));
    AnnounceCompanion(original.get());
    AnnounceCompanion(localMod.get());
    assert(Network::sent.size()==2 && Network::sent[0].hostRefId==npc &&
           Network::sent[1].hostRefId==mirror && !localMod->touched);
    Reset();
    auto localNpc=std::make_shared<RE::Actor>(mirror,&base);
    HostAnnounce(localNpc.get());
    assert(Network::sent.size()==3 && IsOurAnnounced(mirror));
    auto respawn=std::make_shared<RE::Actor>(mirror,&base);
    assert(!IsOurAnnounced(mirror));
    Authority::ours=false;
    HostAnnounce(respawn.get());
    assert(Network::sent.size()==3);
    Authority::ours=true;
    Reset();

    // An FF source can be a legitimate remote companion or just a random
    // encounter. Block only the actual mapped companion and retry a failed call.
    auto follower=place();
    assert(!IsCompanionKey(owner,remote));
    F4SE::SerializationInterface unconfirmed;
    CaptureForSave(); OnSave(&unconfirmed);
    assert(unconfirmed.bytes.empty());
    ConfirmCompanion(owner,remote,localMod.get());
    ConfirmCompanion(owner+1,remote,follower.get());
    assert(blocks==1 && !IsCompanionKey(owner,remote));
    vmReady=false;
    ConfirmCompanion(owner,remote,follower.get());
    ConfirmCompanion(owner,remote,follower.get());
    assert(blocks==2 && IsCompanionKey(owner,remote));
    vmReady=true;
    g_map.at(key).retryBlockAfter-=2s;
    ConfirmCompanion(owner,remote,follower.get());
    ConfirmCompanion(owner,remote,follower.get());
    assert(blocks==3);

    // Losing a form lookup must break the route, not erase origin while the
    // handle survives. A new instance under the same number is independent.
    RE::TESForm::forms.erase(local);
    OnGameLoaded();
    assert(!Resolve(owner,remote) && !IsCompanionKey(owner,remote));
    RE::TESForm::forms[local]=follower.get();
    follower->companion=true;
    assert(!IsOurCompanion(follower.get()) && IsMirrorCopy(local));
    HostAnnounce(follower.get());
    assert(Network::sent.size()==3);
    auto ordinary=place();
    assert(!IsCompanionKey(owner,remote) && blocks==3);
    ConfirmCompanion(owner,remote,follower.get());
    assert(!IsCompanionKey(owner,remote) && blocks==3);
    ConfirmCompanion(owner,remote,ordinary.get());
    assert(IsCompanionKey(owner,remote) && blocks==4);
    F4SE::SerializationInterface runtimeSave;
    CaptureForSave();OnSave(&runtimeSave);
    assert(runtimeSave.bytes.size()==sizeof(MirrorRow));
    Reset();
    assert(!IsCompanionKey(owner,remote));

    RE::Actor candidate(local+3,&temp);
    assert(!MatchesSpawn(&candidate,&expected));
    temp.baseTemplateForm=&expected;
    assert(MatchesSpawn(&candidate,&expected));
    temp.baseTemplateForm=nullptr;
    temp.face=&expected;
    RE::TESLevCharacter list(10,RE::ENUM_FORM_ID::kLVLN);
    RE::Entry entries[]={{&list},{&other}};
    list.leveledLists=entries; list.baseListCount=2;
    assert(!MatchesSpawn(&candidate,&list)); // unrelated NPC and a cycle
    RE::Entry donor{&expected};
    RE::Entry* extra=&donor;
    list.scriptAddedLists=&extra; list.scriptListCount=1;
    assert(MatchesSpawn(&candidate,&list));
    // The save contains one verified remote Hancock, the original, and a
    // same-base runtime actor of unknown origin. Only the verified one may be hidden.
    OnRevert();
    RE::TESNPC hancock(0x22613);
    auto real=std::make_shared<RE::Actor>(0x22615,&hancock);
    auto legacy=std::make_shared<RE::Actor>(0xff0024ef,&hancock);
    constexpr uint32_t savedId=0xff0062c9;
    OnAnnounce(142,real->id,hancock.id,10,20,30,0);
    nearby={legacy.get()};ClientTick();assert(g_inFlight);
    auto live=std::make_shared<RE::Actor>(savedId,&hancock);
    live->space=0; // companion confirmation before the parent cell has attached
    nearby.push_back(live.get());g_flight.at-=1s;ClientTick();
    assert(Resolve(142,real->id)==live.get());
    nearby.clear();
    F4SE::SerializationInterface file;
    CaptureForSave();OnSave(&file);assert(file.bytes.empty());
    live->space=60;
    Explosions::loading=true;
    CaptureForSave();OnSave(&file);
    assert(file.bytes.size()==sizeof(MirrorRow) && !live->disabled && !live->deleted);
    Explosions::loading=false;
    DiscardRestore(); // a failed load before revert keeps the live network route
    assert(Resolve(142,real->id)==live.get());
    OnRevert();
    assert(!live->disabled && !live->deleted && !Resolve(142,real->id));
    auto restore=[&](){
        OnLoadRecord(&file,1,uint32_t(file.bytes.size()));
        assert(!RestorePending());
        OnGameLoaded();
    };
    auto same=[&](){
        auto a=std::make_shared<RE::Actor>(savedId,&hancock);
        a->pos={10,20,30};
        return a;
    };
    auto saved=same();
    restore();
    assert(RestorePending() && IsMirrorCopy(savedId) && !saved->touched);
    Network::sent.clear();
    HostAnnounce(saved.get());AnnounceCompanion(saved.get());
    assert(Network::sent.empty());
    Reset(); // a network disconnect must not lose the save's ownership proof
    FinishRestore();
    assert(!RestorePending() && saved->disabled && !saved->deleted && IsMirrorCopy(savedId));
    assert(!legacy->touched && !real->touched && !IsMirrorCopy(legacy->id));
    F4SE::SerializationInterface again;
    CaptureForSave();OnSave(&again);
    assert(again.bytes==file.bytes);
    // A load without a matching co-save must not inherit identity from the previous load.
    OnRevert();auto oldSave=same();OnGameLoaded();FinishRestore();
    assert(!oldSave->touched && !IsMirrorCopy(savedId));
    for(int bad=0;bad<11;++bad) {
        OnRevert();
        auto a=same();
        auto broken=file;
        if(bad==0)a->base=&other;
        if(bad==1)a->space=12;
        if(bad==2)a->pos.x+=256;
        if(bad==3)a->companion=true;
        if(bad==4)a->workshop=true;
        if(bad==5)broken.missing=hancock.id;
        if(bad==6)broken.bytes.pop_back();
        if(bad==7)broken.bytes.insert(broken.bytes.end(),file.bytes.begin(),file.bytes.end());
        if(bad==8)std::memcpy(broken.bytes.data(),&real->id,4);
        if(bad==9)broken.bytes.clear();
        OnLoadRecord(&broken,bad==10?2:1,bad==9?sizeof(MirrorRow):uint32_t(broken.bytes.size()));
        OnGameLoaded();FinishRestore();
        assert(!a->touched && !IsMirrorCopy(savedId) && !real->touched);
    }
    OnRevert();
    auto first=same();restore();
    auto reused=same();FinishRestore();
    assert(!first->touched && !reused->touched && !IsMirrorCopy(savedId));
    OnRevert();restore();reused->companion=true;FinishRestore();
    assert(!reused->touched && !IsMirrorCopy(savedId) && IsOurCompanion(reused.get()));
    OnRevert();reused->companion=false;restore();OnRevert();FinishRestore();
    assert(!reused->touched && !IsMirrorCopy(savedId));
    RE::TESForm::forms.erase(savedId);
    restore();auto allocatedLater=same();FinishRestore();
    assert(!allocatedLater->touched && !IsMirrorCopy(savedId));
    puts("PASS companion co-save, offline restore, no retransmission, old saves, changed cells, reused IDs and invalid records");
    puts("PASS missing host, suppression recovery, transfer, reconnect, active copies, expired and reused handles");
    puts("PASS dynamic copy identity, no dead spawns, retained corpses, expiry, no echo, activation, reset, load and placement filters");
}
"""

run_check(cpp, 'dynamic-check-')
