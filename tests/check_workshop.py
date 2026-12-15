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
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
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
struct TESObjectREFR : TESForm {
    struct {NiPoint3 location,angle;} data;
    TESForm* base;
    TESObjectREFR* bench;
    bool disabled=false,deleted=false;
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
    NiPoint3 GetPosition() {return {};}
};
namespace BSContainer {enum class ForEachResult {kContinue,kStop};}
struct TES {
    static TES* GetSingleton() {static TES tes; return &tes;}
    std::vector<TESObjectREFR*> refs;
    template<class F> void ForEachReferenceInRange(NiPoint3,float,F fn) {
        for(auto* r:refs) if(fn(r)==BSContainer::ForEachResult::kStop) break;
    }
};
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
""" + section("struct CoopWorldReqMsg {", "struct CoopDropTakenMsg", network) + section(
    "struct CoopBuildPlacedMsg {", "struct CoopRefActivatedMsg", network) + r"""
enum class MessageType {CoopBuildPlaced,CoopBuildMoved,CoopBuildRemoved,CoopWorldSnapshot,CoopRefsHidden};
std::vector<uint32_t> placed,moved,removed;
std::vector<float> sentX;
void Send(MessageType,const CoopBuildPlacedMsg& m) {placed.push_back(m.refFormId); sentX.push_back(m.x);}
void Send(MessageType,const CoopBuildMovedMsg& m) {moved.push_back(m.ownerRefFormId);}
void Send(MessageType,const CoopBuildRemovedMsg& m) {removed.push_back(m.ownerRefFormId);}
void Send(MessageType,const CoopWorldSnapshotMsg&) {}
void Send(MessageType,const CoopRefsHiddenMsg&) {}
namespace F4MP {bool host=true; bool IsHost() {return host;}}
namespace Authority {uint32_t LocalSpace(){return 1;}}
struct NetworkClient {
    static NetworkClient& GetInstance(){static NetworkClient net; return net;}
    uint32_t GetPlayerId(){return 46;}
};
constexpr uint32_t MyKey() {return 999;}
void ScanPluginRefs(bool) {}
void ScanWires(bool) {}
void ScanWorkers(bool) {}
""" + section("constexpr uint32_t kWorkshopItemKeyword", "// Loose props") + section(
    "template <class T>\n        T* Lookup(", "template <class T>\n        void Send") + section(
    "RE::BGSKeyword* ItemKeyword()", "bool WorkshopMenuOpen(") + section(
    "bool Gone(", "void ScanPluginRefs(bool baseline);") + section(
    "bool IsWire(RE::TESObjectREFR* r)\n", "void ScanWires(bool baseline);") + section(
    "void Scan(bool baseline)", "// References we disabled") + section(
    "std::unordered_set<uint32_t> g_hidden;", "RE::NiPoint3 g_lastWorldReq") + section(
    "void Hide(RE::TESObjectREFR*", "void ScanPluginRefs(bool baseline)\n") + section(
    "bool ApplyRemoteScrap(uint32_t", "\n    }\n\n    static void PlaceCopy(") + section(
    "static void RemoveWire(", "\n    namespace\n    {\n        void SendWire(") + section(
    "static void PlaceCopy(const CoopBuildPlacedMsg& m)\n", "std::string ScriptsOn(") + section(
    "bool BuildKey(", "bool SeatKey(") + section(
    "void OnWorldReq(", "// Record 'BLDS'") + section(
    "constexpr uint32_t kRecordBuilds", "\n    }\n\n    void RegisterSerialization(") + r"""

void reset() {
    OnRevert(nullptr);
    RE::TES::GetSingleton()->refs.clear();
    placed.clear(); moved.clear(); removed.clear(); sentX.clear();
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
    house.disabled=true; turret.deleted=true;
    Scan(false);
    std::sort(removed.begin(),removed.end());
    assert(removed==allowed);
    house.disabled=turret.deleted=false;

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
    std::puts("Workshop OK: recipes, scans, snapshots, BLDS round trips, edits, scraps and placement");
}
"""

if __name__ == "__main__":
    run_check(cpp, "workshop-")
