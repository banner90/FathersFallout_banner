"""Exercise real quest send, catch-up and receive paths without starting the game."""
from msvc_check import root, run_check

src = root / "client-ng/src"
coop = (src / "sync/CoopSync.cpp").read_text(encoding="utf-8")
wire = (src / "network/NetworkClient.h").read_text(encoding="utf-8")


def section(text, first, after):
    start = text.index(first)
    return text[start:text.index(after, start)]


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
using Clock = std::chrono::steady_clock;
""" + section(wire, "struct CoopQuestStageMsg {", "struct CoopDynamicActorMsg {") + r"""
namespace RE {
    static unsigned nativeCalls, consoleCalls;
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
struct { bool questCatchUp=false, shareMyQuests=true; } g_settings;
struct { unsigned trackedQuests=0, questStagesApplied=0, applied=0; } g_stats;
enum class MessageType { CoopQuestStage, CoopQuestSnapshotReq };
std::vector<CoopQuestStageMsg> packets;
void Send(MessageType,CoopQuestStageMsg msg){packets.push_back(msg);}
void Send(MessageType,CoopQuestSnapshotReqMsg){}
bool host;
bool IsHost(){return host;}
""" + section(coop, "std::deque<CoopQuestStageMsg> g_questBacklog", "using SetStageFn =") + r"""
bool GameStageDone(uint32_t,uint16_t){return false;}
bool StageDone(uint32_t id,uint16_t stage){return g_stagesDone[id].contains(stage);}
auto DoneStages(RE::TESQuest* q){return q->done;}
""" + section(coop, "bool IsTrackedQuest(", "// ---------- combat animations") + r"""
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
    OnQuestStage({83,ada.id,70,0,1});
    OnQuestStage({83,ada.id,80,0,1});
    OnQuestStage({87,deacon.id,70,0,0});
    OnQuestStage({87,deacon.id,80,0,0});
    OnQuestStage({126,parent.id,210,0,1});
    OnQuestStage({126,parent.id,300,0,1});
    OnQuestStage({126,parent.id,1000,0,1});
    OnQuestStage({126,arena.id,11,0,1});
    OnQuestStage({126,arena.id,1000,0,1});
    DrainQuestBacklog();
    assert(g_questBacklog.empty());
    OnQuestStage({126,arena.id,11,0,0});
    OnQuestStage({126,parent.id,210,0,0});
    host=true;
    OnQuestStage({84,ada.id,80,1,0});
    OnQuestStage({84,deacon.id,90,1,0});
    OnQuestStage({127,arena.id,11,1,0});
    OnQuestStage({127,parent.id,300,1,0});
    assert(arena.currentStage==10 && parent.currentStage==0);
    assert(!RE::nativeCalls && !RE::consoleCalls && packets.empty());
    assert(g_pendingQuestCheck.empty() && g_stagesDone.empty() && g_stagesApplying.empty());
    assert(!g_stats.applied && ada.currentStage==0 && deacon.currentStage==1);
    OnQuestStage({84,deacon.id,405,1,0});
    assert(packets.size()==1 && packets[0].stage==405 && !packets[0].isRequest);
    host=false;
    OnQuestStage({83,story.id,90,0,1});DrainQuestBacklog();
    assert(story.currentStage==90 && deacon.currentStage==405 && RE::nativeCalls==2);
    assert(!RE::consoleCalls && g_stats.applied==2);

    // A local story step that invokes Ada recruitment may run on the player's own PC.
    // Subsequent ordinary stages on that same quest must still work in either direction.
    RE::TESQuest robotStory{0x0b002833,"DLC01MQ04",0,{}};
    RE::TESDataHandler::GetSingleton()->list.push_back(&robotStory);
    packets.clear();
    OnQuestStage({83,robotStory.id,1,0,0});
    assert(robotStory.currentStage==0 && RE::nativeCalls==2);
    assert(robotStory.SetStage(1));
    g_stagesSet={{robotStory.id,1}};
    DrainStagesSet();
    assert(packets.empty() && g_stagesDone[robotStory.id].contains(1));
    OnQuestStage({83,robotStory.id,186,0,1});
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
    assert(other.currentStage==1000);
    std::puts("Companion and Battlezone quest checks passed");
}
"""
run_check(cpp, "companion-quests-")
