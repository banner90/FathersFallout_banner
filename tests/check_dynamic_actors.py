"""Exercise DynamicActors.cpp placement and cleanup against a fake form table and weak handles."""
from pathlib import Path
from msvc_check import run_check

src = (Path(__file__).resolve().parents[1] / 'client-ng/src/sync/DynamicActors.cpp').read_text(encoding='utf-8')


def section(start, stop):
    i = src.index(start)
    return src[i:src.index(stop, i)]


cpp = r"""
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <unordered_map>
#include <unordered_set>
#include <vector>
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
};
struct Entry { TESForm* form; };
struct TESLevCharacter : TESForm {
    using TESForm::TESForm;
    Entry* leveledLists=nullptr;
    Entry** scriptAddedLists=nullptr;
    int baseListCount=0,scriptListCount=0;
};
struct Actor;
struct ObjectRefHandle {
    std::weak_ptr<Actor> weak;
    auto get() const {return weak.lock();}
    explicit operator bool() const {return !weak.expired();}
};
struct Actor : TESForm, std::enable_shared_from_this<Actor> {
    TESNPC* base;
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
    void SetPosition(NiPoint3,bool) {touched=true;}
    void SetHeading(float) {touched=true;}
    NiPoint3 GetPosition() {return {};}
};
struct Console {static void ExecuteCommand(const char*){}};
}
namespace REX {
template<class... T> void INFO(T...) {}
template<class... T> void WARN(T...) {}
}
namespace Range {float Loaded() {return 1000.f;}}
namespace Authority {bool IOwnArea(RE::Actor*) {return true;}}
constexpr uint32_t kRuntimeIdStart=0xff000000;
RE::Actor* Player() {static RE::Actor player(0x14,nullptr);return &player;}
std::vector<RE::Actor*> nearby;
template<class F> void ForEachRuntimeActor(float,F fn) {for(auto* a:nearby) fn(a);}
void BlockActivation(RE::Actor*){}
""" + section('using Clock =', 'RE::PlayerCharacter* Player()') + r"""
bool IsCoopOwned(RE::Actor* a) {return MappedKey(a->id) || Retired(a->id);}
""" + section('float Dist2(', '// Player bodies, test dummies') + section(
    'bool MatchesSpawn(', 'RE::TESFaction* CompanionFaction(') + section(
    'void RemoveLocal(', '\n    }\n\n    void HostAnnounce(') + src[src.index(
    'void OnAnnounce('):].rsplit('\n}', 1)[0] + r"""
int main() {
    using namespace std::chrono_literals;
    constexpr uint32_t owner=39,remote=0xff003da2,local=0xff002fbc;
    const auto key=Key(owner,remote);
    RE::TESNPC expected(0x1c2691),other(0x123456),temp(0xff123456);
    auto place=[&]() {
        auto resident=std::make_shared<RE::Actor>(local+1,&expected);
        auto unrelated=std::make_shared<RE::Actor>(local+2,&other);
        nearby={resident.get()};
        OnAnnounce(owner,remote,expected.id,0,0,0,0);
        ClientTick();
        assert(g_inFlight);
        auto a=std::make_shared<RE::Actor>(local,&expected);
        nearby.push_back(unrelated.get());
        nearby.push_back(a.get());
        g_flight.at-=1s;
        ClientTick();
        nearby.clear();
        assert(!unrelated->touched && !resident->touched);
        assert(Resolve(owner,remote)==a.get() && IsMirrorCopy(local));
        uint32_t id=0,form=0;
        assert(OwnerOf(local,id,form) && id==owner && form==remote);
        return a;
    };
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
    g_announced.at(key).lastSeen-=16s;
    ClientTick();
    assert(present->deleted && present->disabled && !Resolve(owner,remote));
    auto replacement=std::make_shared<RE::Actor>(local,&expected);
    assert(!IsMirrorCopy(local));
    OnAnnounce(owner,remote,expected.id,0,0,0,0);
    ClientTick();
    g_flight.at-=1s;
    nearby={replacement.get()};
    OnGameLoaded();
    assert(!g_inFlight);
    ClientTick(); // new snapshot includes the resident already in the loaded save
    g_flight.at-=1s;
    ClientTick();
    Reset();
    assert(!replacement->touched && !MappedCount());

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
    puts("PASS dynamic copy identity, timeout, reset, load and placement filters");
}
"""

run_check(cpp, 'dynamic-check-')
