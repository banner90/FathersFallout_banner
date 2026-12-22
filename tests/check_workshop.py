"""Run the real workshop synchronization and BLDS paths against a small fake settlement."""
from pathlib import Path

from msvc_check import run_check

src = Path(__file__).resolve().parents[1] / "client-ng/src"
workshop = (src / "sync/Workshop.cpp").read_text(encoding="utf-8")
network = (src / "network/NetworkClient.h").read_text(encoding="utf-8")


def section(start, stop, text=workshop):
    i = text.index(start)
    return text[i:text.index(stop, i)]


cpp = r"""
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace RE {
struct NiPoint3 { float x=0, y=0, z=0; };
enum class ENUM_FORM_ID { kSTAT, kNPC_, kLVLN, kACHR, kREFR, kBNDS };
struct TESForm {
    static inline std::unordered_map<uint32_t,TESForm*> forms;
    static TESForm* GetFormByID(uint32_t id) {
        auto it=forms.find(id);
        return it==forms.end()?nullptr:it->second;
    }
    uint32_t id;
    ENUM_FORM_ID type;
    TESForm(uint32_t form, ENUM_FORM_ID t=ENUM_FORM_ID::kSTAT):id(form),type(t) {forms[id]=this;}
    virtual ~TESForm() {if(GetFormByID(id)==this) forms.erase(id);}
    uint32_t GetFormID() const {return id;}
    ENUM_FORM_ID GetFormType() const {return type;}
    bool Is(ENUM_FORM_ID t) const {return type==t;}
    template<class T> T* As() {return dynamic_cast<T*>(this);}
};
struct TESBoundObject : TESForm {using TESForm::TESForm;};
struct TESRace {
    uint32_t keyword;
    bool HasKeywordID(uint32_t id) const {return keyword==id;}
};
struct TESNPC : TESBoundObject {
    TESRace* race;
    uint32_t keyword;
    TESNPC(uint32_t id,TESRace* r,uint32_t kw=0):TESBoundObject(id,ENUM_FORM_ID::kNPC_),race(r),keyword(kw){}
    TESRace* GetFormRace() const {return race;}
    bool HasKeywordID(uint32_t id) const {return keyword==id;}
};
struct BGSKeyword : TESForm {using TESForm::TESForm;};
struct BGSConstructibleObject {
    BGSKeyword* benchKeyword;
    TESForm* item;
    TESForm* GetCreatedItem() const {return item;}
};
struct TESDataHandler {
    std::vector<BGSConstructibleObject*> recipes;
    static TESDataHandler* GetSingleton() {static TESDataHandler data; return &data;}
    template<class T> std::vector<T*>& GetFormArray() {return recipes;}
};
struct TESObjectREFR;
struct ObjectRefHandle {
    std::weak_ptr<int> lifetime;
    TESObjectREFR* object=nullptr;
    explicit operator bool() const {return !lifetime.expired();}
    std::shared_ptr<TESObjectREFR> get() const {
        auto alive=lifetime.lock();
        return alive?std::shared_ptr<TESObjectREFR>(alive,object):nullptr;
    }
};
struct ExtraPowerLinks {
    struct Element {uint32_t formID,linkType;};
    std::vector<Element> powerLinks;
};
struct ExtraBendableSplineParams {float data[5]{0.05f,1.5f,50,0,0};};
struct ExtraList : ExtraPowerLinks,ExtraBendableSplineParams {
    template<class T> T* GetByType() {return static_cast<T*>(this);}
};
struct TESObjectREFR : TESForm {
    struct {NiPoint3 location,angle;} data;
    TESForm* base;
    TESObjectREFR* bench;
    bool disabled=false,deleted=false,frame=false;
    uint32_t space=1;
    std::shared_ptr<int> lifetime=std::make_shared<int>(0);
    ExtraList* extraList=nullptr;
    ObjectRefHandle GetHandle() {return {lifetime,this};}
    TESObjectREFR(uint32_t id,TESForm* b,TESObjectREFR* link=nullptr)
        :TESForm(id,ENUM_FORM_ID::kREFR),base(b),bench(link){}
    TESForm* GetObjectReference() const {return base;}
    TESObjectREFR* GetLinkedRef(BGSKeyword*) {return bench;}
    NiPoint3 GetPosition() const {return data.location;}
    bool IsDisabled() const {return disabled;}
    bool IsDeleted() const {return deleted;}
    void Enable(bool) {disabled=false;}
    void Disable() {disabled=true;}
    void SetDelete(bool v) {deleted=v;}
    bool Get3D() {return true;}
    void SetLocationOnReference(NiPoint3 p) {data.location=p;}
    void SetAngleOnReference(NiPoint3 a) {data.angle=a;}
    void Update3DPosition(bool) {}
    void Load3D(bool) {}
};
struct Actor : TESObjectREFR {
    Actor(uint32_t id,TESForm* b,TESObjectREFR* link):TESObjectREFR(id,b,link) { type=ENUM_FORM_ID::kACHR; }
    TESNPC* GetNPC() {return base?base->As<TESNPC>():nullptr;}
};
struct PlayerCharacter {
    static PlayerCharacter* GetSingleton() {static PlayerCharacter player; return &player;}
    NiPoint3 pos{};
    NiPoint3 GetPosition() {return pos;}
};
namespace BSContainer {enum class ForEachResult {kContinue,kStop};}
struct TES {
    static TES* GetSingleton() {static TES tes; return &tes;}
    std::vector<TESObjectREFR*> refs;
    template<class F> void ForEachReferenceInRange(NiPoint3 at,float radius,F fn) {
        for(auto* r:refs) {
            auto p=r->GetPosition();
            float dx=p.x-at.x,dy=p.y-at.y,dz=p.z-at.z;
            if(dx*dx+dy*dy+dz*dz<=radius*radius && fn(r)==BSContainer::ForEachResult::kStop) break;
        }
    }
};
enum class BSEventNotifyControl {kContinue};
template<class T> struct BSTEventSource {};
template<class T> struct BSTEventSink {
    virtual BSEventNotifyControl ProcessEvent(const T&,BSTEventSource<T>*)=0;
};
namespace Workshop {
struct WorkshopModeEvent {TESObjectREFR* workshop; bool start;};
BSTEventSink<WorkshopModeEvent>* modeSink=nullptr;
void RegisterForWorkshopModeEvent(BSTEventSink<WorkshopModeEvent>* sink) {
    assert(!modeSink);
    modeSink=sink;
}
bool IsLocationWithinBuildableArea(const TESObjectREFR& bench,NiPoint3 p) {
    return std::fabs(bench.GetPosition().x-p.x)<500.f;
}
}
namespace SplineUtils {void DisconnectSpline(TESObjectREFR& r) {assert(r.base->Is(ENUM_FORM_ID::kBNDS));}}
struct Console {
    static inline int calls=0;
    static void ExecuteCommand(const char*) {++calls;}
};
}
namespace REX {
template<class... T> void INFO(T...) {}
template<class... T> void WARN(T...) {}
}
namespace F4SE {
// Serialize actual v1 rows as words. The fixture holds exactly one BLDS record.
struct SerializationInterface {
    mutable std::vector<uint32_t> data;
    mutable size_t offset=0;
    bool GetNextRecordInfo(uint32_t& type,uint32_t& version,uint32_t& length) const {
        if(offset) return false;
        type='BLDS'; version=1; length=uint32_t(data.size()*4); return true;
    }
    uint32_t ReadRecordData(void* to,uint32_t bytes) const {
        assert(offset+bytes/4<=data.size());
        std::copy_n(data.data()+offset,bytes/4,static_cast<uint32_t*>(to));
        offset+=bytes/4; return bytes;
    }
    uint32_t ReadRecordData(uint32_t& v) const {return ReadRecordData(&v,4);}
    bool OpenRecord(uint32_t type,uint32_t version) const {return type=='BLDS' && version==1;}
    void WriteRecordData(uint32_t v) const {data.push_back(v);}
    void WriteRecordData(const uint32_t* p,uint32_t bytes) const {data.insert(data.end(),p,p+bytes/4);}
    std::optional<uint32_t> ResolveFormID(uint32_t id) const {return id;}
};
}
namespace Wars {
constexpr uint32_t kRecord='WARS';
void OnRevert() {}
void OnSave(const F4SE::SerializationInterface*) {}
void OnLoadRecord(const F4SE::SerializationInterface*,uint32_t,uint32_t) {}
}
namespace DynamicActors {
constexpr uint32_t kMirrorRecord='MIRR';
void OnRevert() {}
void OnSave(const F4SE::SerializationInterface*) {}
void OnLoadRecord(const F4SE::SerializationInterface*,uint32_t,uint32_t) {}
}
""" + section("struct PlayerPositionMsg {", "// Packed:", network) + section(
    "struct CoopWorldReqMsg {", "struct CoopDropTakenMsg", network) + section(
    "struct CoopBuildPlacedMsg {", "struct CoopRefActivatedMsg", network) + section(
    "struct CoopSeatMsg {", "struct CoopNpcActivityMsg", network) + section(
    "struct CoopWirePlacedMsg {", "struct CoopWorkerAssignedMsg", network) + r"""
enum class MessageType {
    CoopBuildPlaced,CoopBuildMoved,CoopBuildRemoved,CoopWorldSnapshot,CoopRefsHidden,CoopWirePlaced,CoopWireRemoved
};
std::vector<uint32_t> placed,moved,removed,wired,cut;
void Send(MessageType,const CoopWirePlacedMsg& m) {wired.push_back(m.wireRefFormId);}
void Send(MessageType,const CoopWireRemovedMsg& m) {cut.push_back(m.wireRefFormId);}
std::vector<float> sentX;
void Send(MessageType,const CoopBuildPlacedMsg& m) {placed.push_back(m.refFormId); sentX.push_back(m.x);}
void Send(MessageType,const CoopBuildMovedMsg& m) {moved.push_back(m.ownerRefFormId);}
void Send(MessageType,const CoopBuildRemovedMsg& m) {removed.push_back(m.ownerRefFormId);}
void Send(MessageType,const CoopWorldSnapshotMsg&) {}
void Send(MessageType,const CoopRefsHiddenMsg&) {}
namespace F4MP {bool host=true; bool IsHost() {return host;}}
namespace Authority {
uint32_t LocalSpace(){return 1;}
uint32_t SpaceOf(const RE::TESObjectREFR* r){return r?r->space:0;}
}
struct NetworkClient {
    static NetworkClient& GetInstance(){static NetworkClient net; return net;}
    uint32_t GetPlayerId(){return 46;}
    bool IsConnected(){return true;}
    std::unordered_map<uint32_t,PlayerPositionMsg> peers;
    auto GetRemotePlayers() {return peers;}
};
constexpr uint32_t MyKey() {return 999;}
bool menu=false;
bool WorkshopMenuOpen() {return menu;}
void PropsTick() {}
void ResolvePending() {}
void WorldTick() {}
void FurnitureTick() {}
void VerifyCopies() {}
void ScanPluginRefs(bool);
namespace Activity {
unsigned seated=0;
bool IsPowerArmorFrame(RE::TESObjectREFR* r) {return r && r->frame;}
RE::TESObjectREFR* SeatOf(RE::Actor*) {return nullptr;}
bool Seat(RE::Actor*,RE::TESObjectREFR* target,uint32_t) {
    assert(!target->frame);
    ++seated;
    return true;
}
void Unseat(RE::Actor*) {}
}
namespace GraphOverride {void Set(RE::Actor*,float,float) {}}
std::unordered_map<uint32_t,uint32_t> bodies;
auto& GetBodies() {return bodies;}
void ScanWorkers(bool) {}
static void RemoveWire(uint32_t);
static RE::TESObjectREFR* MakeWire(RE::TESObjectREFR*,uint32_t,RE::TESObjectREFR*,uint32_t,uint32_t,
    const RE::NiPoint3&,RE::NiPoint3,float,float) {return nullptr;}
""" + section("constexpr uint32_t kWorkshopItemKeyword", "template <class T>\n        void Send") + section(
    "RE::BGSKeyword* ItemKeyword()", "bool WorkshopMenuOpen(") + section(
    "bool Gone(", "void ScanPluginRefs(bool baseline);") + section(
    "struct WireState {", "void Scan(bool baseline)") + section(
    "void Scan(bool baseline)", "// References we disabled") + section(
    "std::unordered_set<uint32_t> g_hidden;", "\n    }\n\n    static void PlaceCopy(") + section(
    "bool BuildKey(", "void FurnitureTick(") + section(
    "static void RemoveWire(uint32_t fid)\n", "\n    namespace\n    {\n        void SendWire(") + section(
    "void SendWire(", "// ---------- settlers' jobs ----------") + section(
    "void OnWirePlaced(", "bool AssignWorker(") + section(
    "static void PlaceCopy(const CoopBuildPlacedMsg& m)\n", "std::string ScriptsOn(") + section(
    "void Tick()", "// ---------- power wires") + section(
    "struct BodySeat {", "\n    }\n\n    bool BuildKey(") + section(
    "void OnFurniture(", "// ---------- co-save:") + section(
    "void OnWorldReq(", "// Record 'BLDS'") + section(
    "constexpr uint32_t kRecordBuilds", "\n    }\n\n    void RegisterSerialization(") + r"""

void flushRemovals() {
    DrainRemovals(std::chrono::steady_clock::now()+std::chrono::seconds(2));
}
void reset() {
    OnRevert(nullptr);
    RE::TES::GetSingleton()->refs.clear();
    RE::PlayerCharacter::GetSingleton()->pos={};
    auto& peers=NetworkClient::GetInstance().peers;
    peers.clear();
    peers[45].playerId=45;
    peers[45].cellId=1;
    F4MP::host=true;
    placed.clear(); moved.clear(); removed.clear(); sentX.clear(); wired.clear(); cut.clear();
}
void loadLink(uint32_t local,Key key) {
    F4SE::SerializationInterface in{{1,local,key.owner,key.ref}};
    OnLoad(&in);
}
void expectLink(uint32_t local,Key key) {
    F4SE::SerializationInterface out;
    OnSave(&out);
    assert((out.data==std::vector<uint32_t>{1,local,key.owner,key.ref}));
}
void receiveEdit(Key key) {
    OnMoved({45,key.owner,key.ref,75,0,0,1,0,0});
    OnRemoved({45,key.owner,key.ref});
    flushRemovals();
}


// Model the 447 linked objects that disappeared from one co-save. Actual
// positions and lifecycle transitions here are deliberately controlled inputs.
void checkSettlements(RE::TESBoundObject& wall,RE::TESObjectREFR& bench) {
    constexpr uint32_t count=447,first=0xff100000,source=0xff200000;
    RE::TESObjectREFR remoteBench(0x54baf,&wall);
    remoteBench.data.location.x=30000;
    std::vector<std::unique_ptr<RE::TESObjectREFR>> homes;
    F4SE::SerializationInterface links{{count}};
    for(uint32_t i=0;i<count;++i) {
        auto& obj=homes.emplace_back(std::make_unique<RE::TESObjectREFR>(first+i,&wall,&remoteBench));
        obj->data.location.x=remoteBench.data.location.x+i;
        links.data.insert(links.data.end(),{obj->id,555,source+i});
    }
    auto restart=[&] {
        reset();
        links.offset=0;
        OnLoad(&links);
        OnGameLoaded();
        g_activeBench=bench.id;
    };
    auto noLoss=[&] {
        assert(removed.empty() && g_tracked.size()==count && g_byKey.size()==count);
        F4SE::SerializationInterface out;
        OnSave(&out);
        assert(out.data.size()==1+3*count && out.data.front()==count);
        for(uint32_t i=0;i<count;++i) assert(g_byKey.at({555,source+i})==first+i);
    };
    auto& refs=RE::TES::GetSingleton()->refs;
    restart();
    for(auto& obj:homes) RE::TESForm::forms.erase(obj->id);
    Scan(true); Scan(false);
    noLoss();
    for(auto& obj:homes) {
        RE::TESForm::forms[obj->id]=obj.get();
        obj->disabled=true;
        refs.push_back(obj.get());
    }
    Scan(true); Scan(false);
    noLoss();
    // Adjacent workshop, close enough for the radius scan but linked elsewhere.
    for(auto& obj:homes) {
        obj->disabled=false;
        obj->data.location.x-=29000;
    }
    remoteBench.data.location.x=1000;
    Scan(true);
    for(auto& obj:homes) obj->deleted=true;
    Scan(false);
    noLoss();
    for(auto& obj:homes) {
        obj->deleted=false;
        obj->bench=&bench;
        obj->data.location.x-=1000;
    }
    // A missing lookup or a disabled building after the opening scan is
    // insufficient too. A reused numeric ID must not inherit that witness.
    Scan(true);
    refs.clear();
    for(auto& obj:homes) RE::TESForm::forms.erase(obj->id);
    Scan(false);
    noLoss();
    for(auto& obj:homes) {
        RE::TESForm::forms[obj->id]=obj.get();
        obj->disabled=true;
    }
    Scan(false);
    noLoss();
    for(auto& obj:homes) {obj->disabled=false; refs.push_back(obj.get());}
    Scan(true);
    {
        RE::TESObjectREFR other(first,&wall,&bench);
        other.deleted=true;
        refs.clear();
        Scan(false);
        noLoss();
    }
    RE::TESForm::forms[first]=homes[0].get();
    // New opening while old deleted references are still resident. Do not
    // carry an observation from a prior edit session into this baseline.
    for(auto& obj:homes) obj->deleted=true;
    Scan(true); Scan(false);
    noLoss();
    for(auto& obj:homes) obj->deleted=false;

    restart();
    auto& peers=NetworkClient::GetInstance().peers;
    auto batch=[&](uint32_t n) {
        for(uint32_t i=0;i<n;++i) OnRemoved({45,555,source+i});
        flushRemovals();
    };
    auto untouched=[&] {
        noLoss();
        for(auto& obj:homes) assert(!obj->disabled && !obj->deleted);
    };
    // All links resolve. A valid sender alone does not establish that the
    // edit took place in this area or even in the same worldspace.
    peers[45].cellId=2;
    batch(1); untouched();
    peers[45].cellId=0;
    batch(1); untouched();
    peers[45].cellId=1;
    peers[45].x=kScanRadius+1.f;
    batch(1); untouched();
    peers[45].x=0;
    OnRemoved({63,555,source}); // no position for this sender
    flushRemovals(); untouched();

    // Recheck position and identity after the quiet period. A disconnect,
    // a cell change or an ID reuse during the delay must cancel the edit.
    OnRemoved({45,555,source});
    const auto queued=g_removals.at(45).last;
    DrainRemovals(queued+std::chrono::milliseconds(499));
    untouched();
    peers[45].cellId=2;
    DrainRemovals(queued+std::chrono::milliseconds(500));
    untouched();
    assert(g_removals.empty());
    peers[45].cellId=1;
    OnRemoved({45,555,source});
    peers.erase(45);
    flushRemovals(); untouched();
    restart();
    OnRemoved({45,555,source});
    {
        RE::TESObjectREFR recycled(first,&wall,&bench);
        flushRemovals(); untouched();
        assert(!recycled.deleted && !recycled.disabled);
    }
    RE::TESForm::forms[first]=homes[0].get();

    restart();
    OnRemoved({45,555,source});
    OnMoved({45,555,source,10,0,0,0,0,0});
    flushRemovals(); untouched();
    OnRemoved({45,555,source});
    CoopBuildPlacedMsg refreshed{};
    refreshed.ownerKey=555; refreshed.refFormId=source;
    OnPlaced(refreshed);
    flushRemovals(); untouched();
    restart();
    batch(count); untouched(); // none of the first few may be applied early
    restart();
    batch(9); untouched();
    restart();
    // Only sender 45 overflowed. Sender 47's edit of a third party's object
    // must still work, even though neither sender is the persistent owner.
    for(uint32_t i=0;i<9;++i) OnRemoved({45,555,source+i});
    peers[47]=peers[45];
    peers[47].playerId=47;
    OnRemoved({47,555,source+9});
    flushRemovals();
    assert(g_tracked.size()==count-1 && homes[9]->deleted && homes[9]->disabled);
    homes[9]->deleted=homes[9]->disabled=false;
    restart();
    batch(8);
    assert(g_tracked.size()==count-8 && g_byKey.size()==count-8);
    for(uint32_t i=0;i<count;++i)
        assert(homes[i]->disabled==(i<8) && homes[i]->deleted==(i<8));
    for(auto& obj:homes) obj->disabled=obj->deleted=false;
    reset();
}

void checkWires(RE::TESBoundObject& wall,RE::TESBoundObject& spline,RE::TESObjectREFR& bench) {
    RE::TESObjectREFR pole(0x54bb0,&wall),wire(0xff000abc,&spline);
    RE::ExtraList links;
    links.powerLinks={{bench.id,0},{pole.id,0}};
    wire.extraList=&links;
    const Key key{MyKey(),wire.id};
    auto& refs=RE::TES::GetSingleton()->refs;
    auto intact=[&] {
        assert(cut.empty() && g_wires.at(wire.id).key==key && g_wireByKey.at(key)==wire.id);
    };
    reset();
    g_activeBench=bench.id;
    Scan(true);
    refs={&wire};
    Scan(false);
    assert(wired==std::vector<uint32_t>{wire.id});
    Scan(true);
    refs.clear();
    RE::TESForm::forms.erase(wire.id);
    Scan(false); intact();
    Scan(true); intact();
    RE::TESForm::forms[wire.id]=&wire;
    wire.disabled=true;
    Scan(false); intact();
    Scan(true); intact();
    wire.disabled=false;
    refs={&wire};
    wire.data.location.x=900;
    Scan(true);
    wire.deleted=true;
    Scan(false); intact(); // nearby, outside this bench's buildable area
    wire.deleted=false;
    wire.data.location.x=5;
    Scan(true);
    wire.deleted=true;
    Scan(false);
    Scan(false);
    assert(cut==std::vector<uint32_t>{wire.id});
    assert(!g_wires.contains(wire.id) && !g_wireByKey.contains(key));

    reset();
    wire.deleted=false;
    refs={&wire};
    g_activeBench=bench.id;
    Scan(false);
    intact();
    // Wires and builds share the same burst budget, even if earlier keys
    // in the batch are already absent in this save.
    OnWireRemoved({45,key.owner,key.ref});
    for(uint32_t i=0;i<8;++i) OnRemoved({45,555,0xff300000+i});
    flushRemovals();
    intact();
    assert(!wire.deleted && !wire.disabled);
    CoopWirePlacedMsg reshape{45,key.owner,key.ref,wall.id};
    reshape.aRef=bench.id; reshape.bRef=pole.id;
    assert(ApplyWire(reshape));
    intact();
    assert(!wire.deleted && !wire.disabled);
    reshape.baseFormId=spline.id;
    g_wires.at(wire.id).key.owner++;
    assert(!ApplyWire(reshape));
    g_wires.at(wire.id).key=key;
    intact();
    assert(!wire.deleted && !wire.disabled);
    CoopWirePlacedMsg waiting{45,key.owner,key.ref,spline.id};
    OnWirePlaced(waiting);
    ++waiting.wireRefFormId;
    OnWirePlaced(waiting);
    assert(g_wireRetry.size()==2);
    OnWireRemoved({45,key.owner,key.ref});
    assert(!wire.disabled && !wire.deleted);
    flushRemovals();
    assert(wire.deleted && wire.disabled && !g_wireByKey.contains(key) && !g_wires.contains(wire.id));
    assert(g_wireRetry.size()==1 && g_wireRetry.front().first.wireRefFormId==waiting.wireRefFormId);
    reset();
}

void checkFurniture(RE::TESBoundObject& wall,RE::Actor& body) {
    reset();
    bodies[45]=body.id;
    RE::TESObjectREFR seat(0x552,&wall),frame(0x553,&wall);
    frame.frame=true;
    uint32_t owner=1,ref=1;
    assert(!SeatKey(&frame,owner,ref) && !owner && !ref);
    OnFurniture({45,0,frame.id,0});
    assert(!g_bodySeat.contains(45) && Activity::seated==0);
    BodySeat stale{frame.id};
    ApplyBodySeat(45,stale);
    assert(Activity::seated==0);
    assert(SeatKey(&seat,owner,ref) && !owner && ref==seat.id);
    OnFurniture({45,owner,ref,0});
    assert(g_bodySeat.at(45).furn==seat.id && Activity::seated==1);
    OnFurniture({45,0,0,0});
    assert(!g_bodySeat.contains(45));
    bodies.clear();
    reset();
}

void checkCleanup(RE::TESBoundObject& wall,RE::TESObjectREFR& bench) {
    RE::TESObjectREFR house(0xff000455,&wall,&bench);
    const Key key{555,0xff003da2};
    const CoopBuildPlacedMsg queued{45,555,0xff005242,wall.id,bench.id};
    const CoopBuildPlacedMsg pending{45,555,0xff005244,wall.id,bench.id};
    for(bool reloading : {false,true}) {
        reset();
        loadLink(house.id,key);
        OnGameLoaded();
        g_activeBench=bench.id;
        RE::TES::GetSingleton()->refs={&house};
        Scan(true);
        OnPlaced(queued);
        PlaceCopy(pending);
        assert(!g_toPlace.empty() && !g_pending.empty());
        assert(g_byKey.at({pending.ownerKey,pending.refFormId})==0);
        g_verify.emplace_back(house.id,std::chrono::steady_clock::now());
        g_openBench=bench.id;
        g_worldReqSent=true;
        g_menuWasOpen=true;
        g_wireRetry.emplace_back(CoopWirePlacedMsg{},std::chrono::steady_clock::now());
        g_scrapRetry.emplace(0x13701,std::chrono::steady_clock::now());
        OnRemoved({45,key.owner,key.ref});
        assert(g_removals.at(45).items.size()==1 && g_observed.contains(house.id));
        if(reloading) {
            OnRevert(nullptr);
            assert(g_byKey.empty() && g_tracked.empty());
            loadLink(house.id,key); // same numeric IDs after loading another save
            OnGameLoaded();
        } else {
            Reset();
        }
        assert(g_toPlace.empty() && g_pending.empty() && g_verify.empty());
        assert(g_wireRetry.empty() && g_scrapRetry.empty());
        assert(!g_worldReqSent && !g_menuWasOpen && !g_activeBench && !g_openBench.load());
        assert(g_observed.empty() && g_removals.empty());
        assert(!g_byKey.contains({pending.ownerKey,pending.refFormId}));
        flushRemovals();
        assert(!house.disabled && !house.deleted);
        assert(LocalFor(key.owner,key.ref)==house.id);
        expectLink(house.id,key);
    }
    reset();
}

int main() {
    using Type=RE::ENUM_FORM_ID;
    RE::BGSKeyword workshop(kWorkshopItemKeyword),exterior(0x5a0c8),other(0x1234);
    RE::TESRace human{0x13794},robotRace{0x2cb73},turretRace{0xb2bf3};
    RE::TESNPC farmer(0x113340,&human),robot(0x1001eed,&robotRace),unknown(0x11223,nullptr);
    RE::TESNPC gun(0xb3036,&turretRace),light(0x22b18d,nullptr,0xb2bf3);
    RE::TESNPC hostile(0x23201,&turretRace),special(0x23202,&turretRace);
    RE::TESBoundObject wall(0x4970),leveled(0x7788,Type::kLVLN),spline(0x4848,Type::kBNDS);
    RE::TESBoundObject transient(0xff023456),zero(0);
    RE::BGSConstructibleObject good{&exterior,&gun},direct{&exterior,&light},wrongBench{&other,&special},
        noBench{nullptr,&hostile},wrongType{&exterior,&robot},noItem{&exterior,nullptr};
    assert(!IsBuildBase(&gun)); // an early check before recipes load must not freeze an empty cache
    RE::TESDataHandler::GetSingleton()->recipes={nullptr,&good,&direct,&noBench,&wrongBench,&wrongType,&noItem};
    assert(IsBuildBase(&gun) && IsBuildBase(&light) && IsBuildBase(&wall));
    assert(!IsBuildBase(&hostile) && !IsBuildBase(&special) && !IsBuildBase(&robot));
    assert(!IsBuildBase(&farmer) && !IsBuildBase(&unknown) && !IsBuildBase(&leveled));
    assert(!IsBuildBase(&transient) && !IsBuildBase(&zero) && !IsBuildBase(nullptr) && !IsBuildBase(&other));

    RE::TESObjectREFR bench(0x54bae,&wall),house(0xff000111,&wall,&bench),wire(0xff000112,&spline,&bench);
    RE::Actor person(0xff001970,&farmer,&bench),turret(0xff000113,&gun,&bench),bot(0xff000114,&robot,&bench);
    RE::Actor quest(0x13701,&farmer,&bench),enemy(0xff000115,&hostile,&bench);
    RE::TESObjectREFR unlinked(0xff000116,&wall),fake(0xff000117,&gun,&bench);
    RE::Actor badActor(0xff000118,&wall,&bench);
    assert(!IsBuildReference(&fake) && !IsBuildReference(&badActor) && !IsBuildReference(&quest));
    auto& near=RE::TES::GetSingleton()->refs;
    near={&person,&house,&turret,&bot,&enemy,&quest,&wire,&unlinked,&fake,&badActor};
    const std::vector<uint32_t> allowed{house.id,turret.id};
    std::vector<uint32_t> seen;
    ForEachBuilt([&](auto* ref){seen.push_back(ref->GetFormID());});
    assert(seen==allowed);
    assert(!FindNewCopy(&bench,farmer.id) && FindNewCopy(&bench,gun.id)==&turret);
    Scan(false);
    assert(placed==allowed);
    person.data.location.x=10; bot.data.location.x=11;
    house.data.location.x=23; turret.data.location.x=24;
    Scan(false);
    assert(moved==allowed && removed.empty());
    RE::TESForm::forms.erase(house.id);
    near.clear();
    Scan(false);
    assert(removed.empty() && !LocalFor(MyKey(),house.id));
    RE::TESForm::forms[house.id]=&house;
    assert(LocalFor(MyKey(),house.id)==house.id);
    // An explicit deletion requires a live witness in this workshop session.
    near={&house,&turret};
    RegisterWorkshopEvents();
    RegisterWorkshopEvents(); // mode sink must be registered only once
    assert(RE::Workshop::modeSink);
    RE::Workshop::modeSink->ProcessEvent({&bench,true},nullptr);
    menu=true;
    Tick();
    assert(g_activeBench==bench.id && removed.empty());
    house.disabled=true; turret.deleted=true;
    RE::Workshop::modeSink->ProcessEvent({nullptr,false},nullptr);
    menu=false;
    Tick(); // close event must keep the bench through the last scan
    assert(!g_activeBench && g_observed.empty());
    Tick();
    assert(removed==std::vector<uint32_t>{turret.id});
    assert(g_tracked.contains(house.id) && !g_tracked.contains(turret.id));
    house.disabled=turret.deleted=false;
    assert(LocalFor(MyKey(),house.id)==house.id);

    // Snapshot of a pre-existing settlement and its previously stored position.
    reset();
    near={&person,&house,&turret,&bot};
    loadLink(house.id,{MyKey(),house.id});
    OnWorldReq({45,0,0,0,1});
    assert(placed==allowed && sentX[0]==23 && sentX[1]==24);
    reset();
    near={&person,&house,&turret,&bot};
    F4MP::host=false;
    OnWorldSnapshot({45,46,0,0,0,100,0,0});
    assert(!person.disabled && !bot.disabled && house.disabled && turret.disabled);
    UnhideAll("test");
    assert(!house.disabled && !turret.disabled);
    F4MP::host=true;

    // Old v1 BLDS data could name an unresolvable form, a resident or a robot.
    // A pending or isolated row must survive round-trip serialization verbatim.
    for (auto* actor : {&person,&bot,&enemy}) {
        for (bool own : {true,false}) {
            reset();
            const Key key=own?Key{MyKey(),actor->id}:Key{555,0xff005242};
            RE::TESForm::forms.erase(actor->id);
            loadLink(actor->id,key);
            OnGameLoaded();
            Scan(false);
            receiveEdit(key);
            assert(!LocalFor(key.owner,key.ref) && removed.empty());
            expectLink(actor->id,key);
            RE::TESForm::forms[actor->id]=actor;
            const float x=actor->data.location.x;
            receiveEdit(key); // first arriving edit, before any validating scan
            uint32_t owner=0,ref=0;
            assert(!BuildKey(actor,owner,ref) && !LocalBuild(key.owner,key.ref));
            assert(actor->data.location.x==x && !actor->deleted && !actor->disabled);
            near={actor};
            Scan(false);
            OnWorldReq({45,0,0,0,1});
            actor->disabled=true;
            Scan(false);
            actor->disabled=false;
            assert(removed.empty() && moved.empty() && placed.empty());
            // Once blocked, a later building reusing the actor ID cannot inherit old edits.
            {
                RE::TESObjectREFR replacement(actor->id,&wall,&bench);
                near={&replacement};
                Scan(false);
                receiveEdit(key);
                assert(!BuildKey(&replacement,owner,ref));
                assert(!replacement.disabled && !replacement.deleted && replacement.data.location.x==0);
                near.clear();
            }
            RE::TESForm::forms[actor->id]=actor;
            expectLink(actor->id,key);
        }
    }

    // Resolved rows must still point to the exact owner/ref pair in both tables.
    for (RE::TESObjectREFR* build : std::array<RE::TESObjectREFR*,2>{&house,&turret}) {
        reset();
        const Key goodKey{555,0xff003da2},badKey{556,goodKey.ref};
        loadLink(build->id,goodKey);
        auto* oldBase=build->base;
        build->base=nullptr;
        OnGameLoaded();
        Scan(false);
        assert(removed.empty() && !LocalBuild(goodKey.owner,goodKey.ref));
        expectLink(build->id,goodKey);
        build->base=oldBase;
        uint32_t owner=0,ref=0;
        assert(BuildKey(build,owner,ref) && owner==goodKey.owner && ref==goodKey.ref);
        assert(LocalFor(owner,ref)==build->id);
        g_byKey[badKey]=build->id;
        const float x=build->data.location.x;
        receiveEdit({0,build->id});
        receiveEdit({MyKey(),build->id});
        receiveEdit(badKey);
        assert(build->data.location.x==x && !build->disabled && !build->deleted);
        OnMoved({45,owner,ref,65,0,0,1,0,0});
        assert(build->data.location.x==65 && build->data.angle.x==1);
        OnRemoved({45,owner,ref});
        assert(!build->deleted && !build->disabled);
        flushRemovals();
        assert(build->deleted && build->disabled && !LocalBuild(owner,ref));
        build->deleted=build->disabled=false;
    }

    reset();
    loadLink(quest.id,{MyKey(),quest.id});
    receiveEdit({0,quest.id});
    assert(!quest.disabled && !quest.deleted && quest.data.location.x==0);
    assert(LocalFor(0,bench.id)==bench.id && !LocalFor(0,person.id));
    CoopRefsHiddenMsg hidden{45,0,3,{quest.id,person.id,house.id}};
    OnRefsHidden(hidden);
    F4MP::host=false;
    hidden.targetId=46;
    OnRefsHidden(hidden);
    RemoveWire(person.id);
    RemoveWire(wire.id);
    assert(wire.deleted && wire.disabled);
    assert(!quest.disabled && !quest.deleted && !person.disabled && !person.deleted && !house.disabled);

    // A stale placement must be filtered before any console command is issued.
    reset();
    CoopBuildPlacedMsg msg{45,555,0xff005242,farmer.id,bench.id};
    PlaceCopy(msg);
    msg.baseFormId=leveled.id; PlaceCopy(msg);
    msg.baseFormId=hostile.id; PlaceCopy(msg);
    msg.baseFormId=robot.id; PlaceCopy(msg);
    msg.baseFormId=gun.id; msg.workshopFormId=quest.id; PlaceCopy(msg);
    assert(!RE::Console::calls && g_pending.empty());
    msg.workshopFormId=bench.id;
    PlaceCopy(msg); PlaceCopy(msg);
    assert(RE::Console::calls==1 && g_pending.size()==1);
    checkSettlements(wall,bench);
    checkWires(wall,spline,bench);
    checkCleanup(wall,bench);
    checkFurniture(wall,person);
    std::puts("Workshop OK: recipes, BLDS, edits, snapshots, 447 links, local and remote removals, wires, resets and seats");
}
"""

if __name__ == "__main__":
    run_check(cpp, "workshop-")
