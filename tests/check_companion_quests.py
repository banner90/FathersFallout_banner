"""Exercise quest send, catch-up, modal pause, travel and receive paths without starting the game."""
from msvc_check import root, run_check

src = root / "client-ng/src"
coop = (src / "sync/CoopSync.cpp").read_text(encoding="utf-8")
wire = (src / "network/NetworkClient.h").read_text(encoding="utf-8")


def section(text, first, after):
    start = text.index(first)
    return text[start:text.index(after, start)]


for start, end in (("void OnGameLoaded()", "void OnDisconnected()"),
                   ("void OnDisconnected()", "bool GetPlayerVitals(")):
    assert "ResetQuestSync();" in section(coop, start, end)
tick = section(coop, "void Tick()", "static void ResetBodyEquipment()\n    {")
assert tick.index("RefreshQuestContext();") < tick.index("net.DrainCoopInbox()") < tick.index("DrainQuestBacklog();")
assert "OnQuestStage(*m, item.receivedAt)" in coop

cpp = r"""
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>
using namespace std::chrono_literals;
struct Clock {
    using time_point=std::chrono::steady_clock::time_point;
    static inline time_point t{100s};
    static auto now(){return t;}
};
struct NetworkClient {
    uint64_t session=1;
    static NetworkClient& GetInstance(){static NetworkClient n;return n;}
    uint64_t ActiveSession() const{return session;}
};
namespace Authority {
    uint32_t owner=126;
    bool known=true;
    uint32_t HostId(){return owner;}
    bool HostAreaKnown(){return known;}
}
namespace WorldPause {
    bool paused=false;
    bool LocalPaused(){return paused;}
}
bool travel=false;
bool QuestTravelPending(){return travel;}
""" + section(wire, "struct CoopQuestStageMsg {", "struct CoopDynamicActorMsg {") + r"""
namespace RE {
    static unsigned nativeCalls, consoleCalls;
    struct UI {
        int menuMode=0;
        std::string menu;
        bool GetMenuOpen(const char* name) const {return menu==name;}
        static UI* GetSingleton(){static UI ui;return &ui;}
    };
    bool promptNext=false;
    struct TESQuest {
        uint32_t id;
        std::string formEditorID;
        uint16_t currentStage;
        std::vector<uint16_t> done;
        bool canSet = true;
        uint32_t GetFormID() const {return id;}
        const char* GetFullName() const {return "localized title";}
        bool SetStage(uint16_t stage) {
            ++nativeCalls;
            if(promptNext){promptNext=false;UI::GetSingleton()->menu="MessageBoxMenu";}
            if (canSet) currentStage=stage;
            return canSet;
        }
    };
    struct TESDataHandler {
        std::vector<TESQuest*> list;
        static TESDataHandler* GetSingleton(){static TESDataHandler dh;return &dh;}
        template<class T> auto& GetFormArray(){return list;}
    };
    namespace Console { void ExecuteCommand(const char*){++consoleCalls;} }
}
namespace REX { template<class... Args> void INFO(Args...){} }
template<class T> T* LookupForm(uint32_t fid) {
    for(auto* q:RE::TESDataHandler::GetSingleton()->list) if(q->id==fid)return q;
    return nullptr;
}
struct { bool questCatchUp=false, shareMyQuests=true, quests=true; } g_settings;
struct { unsigned trackedQuests=0, questStagesApplied=0, applied=0; } g_stats;
enum class MessageType { CoopQuestStage, CoopQuestSnapshotReq };
std::vector<CoopQuestStageMsg> packets;
void Send(MessageType,CoopQuestStageMsg msg){packets.push_back(msg);}
unsigned requests=0;
void Send(MessageType,CoopQuestSnapshotReqMsg){++requests;}
bool host;
bool IsHost(){return host;}
""" + section(coop, "std::deque<CoopQuestStageMsg> g_questBacklog", "using SetStageFn =") + r"""
bool GameStageDone(uint32_t,uint16_t){return false;}
bool StageDone(uint32_t id,uint16_t stage){return g_stagesDone[id].contains(stage);}
auto DoneStages(RE::TESQuest* q){return q->done;}
""" + section(coop, "bool IsTrackedQuest(", "// ---------- combat animations") + r"""
void OnQuestStage(const CoopQuestStageMsg& m){OnQuestStage(m,Clock::now());}
void tick(int n=1) {
    while(n-- > 0) {
        Clock::t+=100ms;
        RefreshQuestContext();
        if(g_settings.quests) DrainQuestBacklog();
    }
}
int main(){
    // Real editor IDs, arbitrary full IDs so a DLC load-order change cannot affect protection.
    RE::TESQuest ada{0x090024de,"DLC01COMRobotCompanion",0,{10,70,80}};
    RE::TESQuest deacon{0xbbd9b,"COMDeacon",1,{1,70,80,405}};
    RE::TESQuest story{0x900,"OtherQuest",10,{10,70,80}};
    RE::TESQuest arena{0x0a0295c8,"DLC04GZBattlezone",0,{10,11,65,1000}};
    RE::TESQuest parent{0x0a01e34a,"dlc04gzMAINquest",0,{210,300,1000}};
    RE::TESDataHandler::GetSingleton()->list={&ada,&deacon,&story,&arena,&parent};
    for(const auto* quest:{"COMCait","COMCodsworth","COMCurie","COMDanse","comDEACON",
        "COMHancock","COMMacCready","COMNick","COMPiper","COMPreston","COMStrong","COMX688",
        "DLC01COMRobotCompanion","DLC01COMRobotCompanionBleep","DLC01COMRobotCompanionOther",
        "DLC03_COMOldLongfellow","DLC04COMGage"}) {
        assert(IsLocalCompanionStage(quest,80) && IsLocalCompanionStage(quest,90));
        assert(!IsLocalCompanionStage(quest,405));
    }
    assert(IsLocalCompanionStage("COMCurie",50) && IsLocalCompanionStage("COMCurie",85));
    assert(IsLocalCompanionStage("COMPrestonTalk",10) && IsLocalCompanionStage("Followers",10));
    assert(IsLocalCompanionStage("COMDeacon",91) && IsLocalCompanionStage("COMDanse",91));
    assert(IsLocalCompanionStage("ComX688",91) && IsLocalCompanionStage("COMMacCreadyQuest",40));
    assert(IsLocalCompanionStage("DLC01MQ04",3) && IsLocalCompanionStage("DLC01MQ05",1));
    assert(!IsLocalCompanionStage("DLC01MQ04",186) && !IsLocalCompanionStage("DLC01MQ05",400));
    assert(!IsLocalCompanionStage("COMDeaconCustom",80) && !IsLocalCompanionStage(nullptr,80));

    // Both the poll and the hook can see a local change, as host or as guest.
    for(bool asHost:{false,true}){
        host=asHost;packets.clear();g_questStages.clear();g_questBaseline=false;
        ada.currentStage=0;deacon.currentStage=1;story.currentStage=10;
        arena.currentStage=10;parent.currentStage=0;
        PollQuests();
        ada.currentStage=70;deacon.currentStage=80;story.currentStage=70;
        arena.currentStage=11;parent.currentStage=210;
        PollQuests();
        assert(g_stats.trackedQuests==3);
        assert(packets.size()==1 && packets[0].questFormId==story.id && packets[0].isRequest==!host);
        packets.clear();
        g_stagesSet={{ada.id,80},{deacon.id,90},{deacon.id,405},{arena.id,11},{parent.id,210}};
        DrainStagesSet();
        assert(packets.size()==1 && packets[0].stage==405 && packets[0].isRequest==!host);
        assert(!SendQuestStage(arena.id,11,!host,false) && !SendQuestStage(parent.id,300,!host,false));
    }
    g_stagesDone.clear(); packets.clear();
    host=true;ada.currentStage=80;deacon.currentStage=405;story.currentStage=80;
    arena.currentStage=parent.currentStage=1000;
    OnQuestSnapshotRequest();
    assert(g_snapshotOut.size()==6); // Ada 10, Deacon 1/405, story 10/70/80
    g_snapshotOut.emplace_back(arena.id,11);   // final send guard, even if already queued
    g_snapshotOut.emplace_back(parent.id,1000);
    DrainSnapshotOut();
    assert(packets.size()==6);
    for(const auto& p:packets){
        assert(p.isSnapshot && !p.isRequest);
        if(p.questFormId==ada.id)assert(p.stage==10);
        if(p.questFormId==deacon.id)assert(p.stage==1 || p.stage==405);
    }
    // Unpatched peers can still send a join snapshot, broadcast or request.
    packets.clear();ada.currentStage=0;ada.canSet=false;deacon.currentStage=1;
    arena.currentStage=10;parent.currentStage=0;parent.canSet=false;
    host=false;
    g_settings.questCatchUp=true;
    RefreshQuestContext(); PollQuests(); tick(110);
    assert(requests==1 && g_snapshotRequested);
    OnQuestStage({126,ada.id,70,0,1});
    OnQuestStage({126,ada.id,80,0,1});
    OnQuestStage({126,deacon.id,70,0,0});
    OnQuestStage({126,deacon.id,80,0,0});
    OnQuestStage({126,parent.id,210,0,1});
    OnQuestStage({126,parent.id,300,0,1});
    OnQuestStage({126,parent.id,1000,0,1});
    OnQuestStage({126,arena.id,11,0,1});
    OnQuestStage({126,arena.id,1000,0,1});
    DrainQuestBacklog();
    assert(g_questBacklog.empty());
    OnQuestStage({126,arena.id,11,0,0});
    OnQuestStage({126,parent.id,210,0,0});
    tick();
    host=true;
    OnQuestStage({84,ada.id,80,1,0});
    OnQuestStage({84,deacon.id,90,1,0});
    OnQuestStage({127,arena.id,11,1,0});
    OnQuestStage({127,parent.id,300,1,0});
    tick();
    assert(arena.currentStage==10 && parent.currentStage==0);
    assert(!RE::nativeCalls && !RE::consoleCalls && packets.empty());
    assert(g_pendingQuestCheck.empty() && g_stagesDone.empty() && g_stagesApplying.empty());
    assert(!g_stats.applied && ada.currentStage==0 && deacon.currentStage==1);
    OnQuestStage({84,deacon.id,405,1,0});
    tick();
    assert(packets.size()==1 && packets[0].stage==405 && !packets[0].isRequest);
    host=false;
    OnQuestStage({126,story.id,90,0,1});DrainQuestBacklog();
    assert(story.currentStage==90 && deacon.currentStage==405 && RE::nativeCalls==2);
    assert(!RE::consoleCalls && g_stats.applied==2);

    // A local story step that invokes Ada recruitment may run on the player's own PC.
    // Subsequent ordinary stages on that same quest must still work in either direction.
    RE::TESQuest robotStory{0x0b002833,"DLC01MQ04",0,{}};
    RE::TESDataHandler::GetSingleton()->list.push_back(&robotStory);
    packets.clear();
    OnQuestStage({126,robotStory.id,1,0,0});tick();
    assert(robotStory.currentStage==0 && RE::nativeCalls==2);
    assert(robotStory.SetStage(1));
    g_stagesSet={{robotStory.id,1}};
    DrainStagesSet();
    assert(packets.empty() && g_stagesDone[robotStory.id].contains(1));
    OnQuestStage({126,robotStory.id,186,0,1});
    DrainQuestBacklog();
    assert(robotStory.currentStage==186 && RE::nativeCalls==4);
    assert(robotStory.SetStage(190));
    g_stagesSet={{robotStory.id,190}};
    DrainStagesSet();
    assert(packets.size()==1 && packets[0].isRequest && packets[0].stage==190);
    // Entering the actual arena can still advance the local game. A similarly named
    // quest and matching stage numbers elsewhere must continue to sync.
    packets.clear();
    assert(arena.SetStage(11));
    g_stagesSet={{arena.id,11}};
    DrainStagesSet();
    assert(packets.empty() && arena.currentStage==11);
    RE::TESQuest other{0x0a00beef,"DLC04GZBattlezoneCustom",0,{}};
    RE::TESDataHandler::GetSingleton()->list.push_back(&other);
    OnQuestStage({126,other.id,11,0,1});
    DrainQuestBacklog();
    assert(other.currentStage==11);
    OnQuestStage({126,other.id,1000,0,0});
    tick();
    assert(other.currentStage==1000);

    // The old host's snapshot reached 2000 and then ran the Railroad fragments
    // which trigger the same input lock and delayed fade a second time.
    RE::TESQuest relay{0x901,"MQ206",0,{}};
    RE::TESQuest railroad{0x902,"MQ206RR",0,{}};
    auto& quests=RE::TESDataHandler::GetSingleton()->list;
    quests.insert(quests.end(),{&relay,&railroad});
    const std::vector<uint16_t> relayStages{350,375,500,600,700,1000,1050,1200,2000};
    const std::vector<uint16_t> railroadStages{1000,1050,1100,1200,1300,1400,1475,1500};
    const auto beforeRelay=RE::nativeCalls;
    for(auto stage:relayStages) OnQuestStage({126,relay.id,stage,0,1});
    for(auto stage:railroadStages) OnQuestStage({126,railroad.id,stage,0,1});
    tick(2);
    assert(relay.currentStage==375 && railroad.currentStage==1300 && g_questBacklog.empty());
    assert(RE::nativeCalls==beforeRelay+7 && !RE::consoleCalls);
    for(auto st:relayStages) assert(StageDone(relay.id,st)==(st<500));
    for(auto st:railroadStages) assert(StageDone(railroad.id,st)==(st<1400));
    // A host who actually used the relay still shares earlier progress.
    assert(relay.SetStage(1000) && relay.SetStage(1050));
    relay.done=relayStages;relay.currentStage=2000;
    railroad.done=railroadStages;railroad.currentStage=1500;
    packets.clear();host=true;OnQuestSnapshotRequest();DrainSnapshotOut();host=false;
    std::vector<uint16_t> sentRelay,sentRailroad;
    for(const auto& p:packets){
        if(p.questFormId==relay.id) sentRelay.push_back(p.stage);
        if(p.questFormId==railroad.id) sentRailroad.push_back(p.stage);
    }
    assert((sentRelay==std::vector<uint16_t>{350,375}));
    assert((sentRailroad==std::vector<uint16_t>{1000,1050,1100,1200,1300}));
    packets.clear();

    // No snapshot during the initial trip or on the first frame after a long loading stall.
    ResetQuestSync(); RefreshQuestContext(); PollQuests();
    travel=true; tick(150); assert(requests==1);
    OnQuestStage({126,story.id,91,0,1}); // another joiner's broadcast
    OnQuestStage({126,story.id,92,0,0});
    assert(g_questBacklog.size()==1);
    Clock::t+=160s; travel=false; tick(20);
    assert(requests==1 && story.currentStage==90);
    tick(); assert(requests==2 && story.currentStage==92);
    OnQuestStage({126,story.id,94,0,1},Clock::now()-1s);
    OnQuestStage({125,story.id,95,0,1});
    OnQuestStage({125,story.id,96,0,0});
    assert(g_questBacklog.empty());

    // Reward message opens asynchronously, as in the two Far Harbor traces.
    RE::TESQuest perk{0x03001b43,"DLC03MQ05",950,{}};
    RE::TESQuest second{0x03001b44,"DLC03MQ06",250,{}};
    RE::TESQuest wind{0x0301ac2b,"DLC03MQ06_WindFarmHandling",2,{},false};
    auto& list=RE::TESDataHandler::GetSingleton()->list;
    list.insert(list.end(),{&perk,&second,&wind});
    auto& ui=*RE::UI::GetSingleton();
    OnQuestStage({126,perk.id,1000,0,1});
    OnQuestStage({126,second.id,255,0,1});
    OnQuestStage({126,wind.id,5,0,1});
    OnQuestStage({126,story.id,93,0,0});
    g_settings.shareMyQuests=false;
    assert(!SendsQuestProgress(false));
    tick(4); assert(perk.currentStage==1000 && second.currentStage==250);
    ui.menu="MessageBoxMenu"; tick(150);
    assert(g_questBacklog.size()==3 && second.currentStage==250);
    ui.menu.clear();tick(19);assert(second.currentStage==250);
    tick(); assert(second.currentStage==255 && story.currentStage==92);
    ui.menuMode=1;tick(25);ui.menuMode=0;
    ui.menu="FaderMenu";tick(30);
    ui.menu="LoadingMenu";tick(20);
    assert(story.currentStage==92 && g_questBacklog.size()==2);
    ui.menu.clear(); tick(21);
    assert(wind.currentStage==2 && !RE::consoleCalls && !g_stagesDone.contains(wind.id));
    assert(story.currentStage==93 && g_questBacklog.empty());
    OnQuestStage({126,story.id,94,0,1}); // later unsolicited broadcast
    assert(g_questBacklog.empty());

    // A modal raised by a normal stage stops even the rest of the same tick.
    RE::promptNext=true;
    OnQuestStage({126,story.id,94,0,0}); OnQuestStage({126,story.id,95,0,0});
    assert(SendsQuestProgress(false));
    g_settings.shareMyQuests=true;
    tick();assert(story.currentStage==94 && g_questBacklog.size()==1);
    ui.menu.clear(); WorldPause::paused=true; tick(30); WorldPause::paused=false;
    tick(20);assert(story.currentStage==95);
    travel=true;OnQuestStage({126,story.id,96,0,0});tick(20);
    assert(story.currentStage==95);
    travel=false;tick(21);assert(story.currentStage==96);

    // Skip only the fragments that take over the local screen/controls or trigger a nuke.
    for(const auto& [id,stage]:std::vector<std::pair<const char*,uint16_t>>{
          {"MQ206",500},{"MQ206",600},{"MQ206",700},{"MQ206",1000},{"mq206",1050},{"MQ206",1200},{"MQ206",2000},
          {"MQ206BoS",1400},{"mq206BOS",1500},{"MQ206Min",1400},{"MQ206Min",1450},{"MQ206Min",1475},
          {"MQ206Min",1500},{"MQ206RR",1400},{"mq206rr",1475},{"MQ206RR",1500},
          {"DLC03MQ05",200},{"dlc03mq06A",200},{"MS07b",35},{"ms07B",37},
          {"DLC03MQ06_NukeHandling",100},{"DLC03MQ06_NukeHandling",150},
          {"DLC03MQ06_WindFarmHandling",5}}) {
        RE::TESQuest test{0xb000344,id,0,{},false};list.push_back(&test);
        unsigned before=RE::nativeCalls;
        OnQuestStage({126,test.id,stage,0,0});tick();
        host=true;OnQuestStage({84,test.id,stage,1,0});tick();host=false;
        assert(!SendQuestStage(test.id,stage,false,true));
        assert(!SendQuestStage(test.id,stage,true,false));
        assert(!RE::consoleCalls && RE::nativeCalls==before);
        list.pop_back();
    }
    assert(!IsLocalQuestStage("MQ206Other",1000) && !IsLocalQuestStage("MQ206Other",1050));
    assert(!IsLocalQuestStage("MQ206",400) && !IsLocalQuestStage("MQ206RR",1300));
    assert(!IsLocalQuestStage("MQ206Min",1350) && !IsLocalQuestStage("MQ206BoS",1375));
    assert(!IsLocalQuestStage("MQ206RR",1450) && !IsLocalQuestStage("MQ206BoS",1475));
    assert(!IsLocalQuestStage("MS07b",40) && !IsLocalQuestStage("DLC03MQ05",1000));
    assert(!IsLocalQuestStage("DLC03MQ06",255) && !IsLocalQuestStage("DLC03MQ06_WindFarmHandling",10));
    assert(!IsLocalQuestStage("DLC03MQ06_WindFarmHandlingOther",5));
    wind.canSet=true;assert(wind.SetStage(5)); // native interaction remains intact
    g_stagesSet={{wind.id,5}};packets.clear();DrainStagesSet();assert(packets.empty());
    wind.done={2,5};wind.currentStage=10;
    host=true;OnQuestSnapshotRequest();DrainSnapshotOut();
    bool safe=false;
    for(const auto& p:packets) if(p.questFormId==wind.id){assert(p.stage!=5);safe|=p.stage==10;}
    assert(safe);packets.clear();
    ui.menu="MessageBoxMenu";OnQuestStage({84,story.id,97,1,0});tick(21);
    assert(story.currentStage==96 && packets.empty());
    ui.menu.clear();tick(20);assert(story.currentStage==97 && packets.size()==1);

    // Never let deferred work cross a load, disabled setting, host or session change.
    host=false;ui.menuMode=1;
    for(int i=0;i<4;++i) {
        OnQuestStage({Authority::owner,story.id,98,0,0});tick();assert(!g_questBacklog.empty());
        g_stagesSet={{story.id,20}};g_stagesApplying[story.id].insert(21);
        if(i==0) ResetQuestSync();
        if(i==1) ++NetworkClient::GetInstance().session;
        if(i==2) ++Authority::owner;
        if(i==3) g_settings.quests=false;
        tick();
        assert(g_questBacklog.empty() && g_pendingQuestCheck.empty() && g_stagesSet.empty()
               && g_stagesDone.empty() && g_stagesApplying.empty() && !g_snapshotRequested);
        g_settings.quests=true; tick();
    }
    ui.menuMode=0;tick(30);assert(story.currentStage==97);
    PollQuests(); tick(110); assert(g_snapshotRequested);
    tick(310); // no snapshot reply, and a different player joins later
    OnQuestStage({Authority::owner,story.id,98,0,1});
    assert(g_questBacklog.empty());
    OnQuestStage({Authority::owner,story.id,99,0,0});
    tick();assert(story.currentStage==99);
    std::puts("Companion, Battlezone, MQ206, travel, Far Harbor, modal and quest session checks passed");
}
"""
run_check(cpp, "companion-quests-")
