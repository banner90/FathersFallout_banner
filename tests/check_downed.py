"""Run the real Downed.cpp state machine with a deterministic clock, player and network."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
sync = root / 'client-ng/src/sync'
header = (sync / 'Downed.h').read_text(encoding='utf-8')
source = (sync / 'Downed.cpp').read_text(encoding='utf-8')
# Omit engine/UI dependencies. Compile the production entry points, helper functions and state together.
source = (source[:source.index('        void __stdcall RenderWindow()')] + '    }\n'
          + source[source.index('    void SetGoToHost('):source.index('    void RenderMenu()')] + '}\n')
source = source.replace('using Clock = std::chrono::steady_clock;', 'using Clock = FakeClock;')
cpp = r"""
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <unordered_map>
using namespace std::chrono_literals;
#undef assert
#define assert(ok) do { if (!(ok)) { std::fprintf(stderr, "FAIL: %s at line %d\n", #ok, __LINE__); std::exit(1); } } while(false)
struct FakeClock {
    using time_point = std::chrono::steady_clock::time_point;
    static inline time_point t{};
    static time_point now() { return t; }
};
namespace F4SEMenuFramework::Model { struct WindowInterface { bool IsOpen = false; }; }
namespace REX { void INFO(auto&&...) {} }
struct Position { float x=0, y=0, z=0; };
namespace RE {
namespace SendHUDMessage {
    int count=0;
    std::string last;
    void ShowHUDMessage(const char* text, auto&&...) { last=text; ++count; }
}
struct ActorValueInfo {};
struct ActorValue {
    ActorValueInfo hp, *health=&hp, *speedMult=nullptr;
    static ActorValue* GetSingleton() { static ActorValue av; return &av; }
};
struct PlayerCharacter {
    bool parentCell=true, dead=false, sneaking=false;
    float hp=1;
    int kills=0;
    static PlayerCharacter* GetSingleton() { static PlayerCharacter p; return &p; }
    bool IsDead(bool) { return dead; }
    bool IsSneaking() { return sneaking; }
    bool GetWeaponMagicDrawn() { return false; }
    void DrawWeaponMagicHands(bool) {}
    float GetPermanentActorValue(ActorValueInfo&) { return 100; }
    float GetActorValue(ActorValueInfo&) { return hp; }
    void RestoreActorValue(ActorValueInfo&, float n) { hp += n; }
    Position GetPosition() { return {}; }
    void KillImpl(auto...) { dead=true; ++kills; }
};
}
namespace F4MP {
bool host=true;
bool IsHost() { return host; }
namespace Appearance { std::string NameOf(uint32_t) { return "player"; } }
namespace Coop {
struct Settings { bool downNotDead=true; };
Settings& GetSettings() { static Settings s; return s; }
}
namespace Wars {
bool active=false;
bool Mode() { return active; }
namespace Teams { bool Friendly(uint32_t) { return true; } }
namespace Death {
bool pending=false, died=false;
bool Pending() { return pending; }
void ClearPending() { pending=false; }
void DieNow() { died=true; }
}
}
namespace Network {
struct CoopReviveMsg { uint32_t senderId, targetId; };
struct CoopDownedMsg { uint32_t senderId; uint8_t downed; float secondsLeft; };
enum class MessageType { CoopDowned, CoopRevive };
struct NetworkClient {
    bool connected=true;
    std::string target="room";
    std::unordered_map<uint32_t,Position> peers;
    int revives=0;
    uint32_t lastTarget=0;
    float sentLeft=0;
    static NetworkClient& GetInstance() { static NetworkClient n; return n; }
    bool IsConnected() { return connected; }
    uint32_t GetPlayerId() { return connected?1:0; }
    auto SessionTarget() { return target; }
    auto GetRemotePlayers() { return peers; }
    void SendPacket(MessageType t, const void* data, size_t) {
        assert(connected);
        if (t==MessageType::CoopRevive) {
            ++revives;
            lastTarget=static_cast<const CoopReviveMsg*>(data)->targetId;
        }
        else sentLeft=static_cast<const CoopDownedMsg*>(data)->secondsLeft;
    }
};
}
}
"""
cpp += '\n'.join(line for line in (header + '\n' + source).splitlines()
                 if not line.startswith(('#include "', '#pragma once')))
cpp += r"""
using namespace F4MP;
using namespace F4MP::Downed;
auto& net=Network::NetworkClient::GetInstance();
auto& player=*RE::PlayerCharacter::GetSingleton();
auto& t=FakeClock::t;
int travels=0;
bool nearSeconds(float a, float b) { return std::abs(a-b)<0.001f; }
void start(bool asHost=true, bool wars=false) {
    Reset();
    host=asHost; Wars::active=wars; Wars::Death::died=false;
    net={}; net.peers[2]={}; player={}; travels=0;
    Wars::Death::pending=true;
    Tick();
    assert(IsDown() && nearSeconds(SecondsLeft(),wars?60:90));
}
void drop() {
    net.connected=false; net.peers.clear(); OnDisconnected();
}
int main() {
    SetGoToHost([](bool) { ++travels; return net.connected && net.peers.contains(2); });
    assert(!HoldsDeath());  // alone
    net.peers[2]={}; Coop::GetSettings().downNotDead=false;
    assert(!HoldsDeath());
    Coop::GetSettings().downNotDead=true;
    assert(HoldsDeath());

    // Lost positions, then a transport failure. Neither starts a new 90-second wait.
    start(); t+=2s; g_choice=static_cast<int>(Choice::Wait); Tick();
    t+=15s; net.peers.clear(); Tick();
    assert(IsDown() && HoldsDeath() && !player.dead && nearSeconds(SecondsLeft(),73));
    t+=6s; drop(); TickOffline();
    assert(IsDown() && HoldsDeath() && nearSeconds(SecondsLeft(),67));
    t+=66s; TickOffline();
    assert(!player.dead && nearSeconds(SecondsLeft(),1));
    t+=1s; g_choice=static_cast<int>(Choice::Wait); TickOffline(); TickOffline();
    assert(!IsDown() && !HoldsDeath() && player.kills==1 && !Wars::Death::Pending());

    start(); t+=6s; net.peers.clear(); Tick(); t+=3s; net.peers[2]={}; Tick();
    OnRevive({2,1});
    assert(!IsDown() && player.hp==35 && !Wars::Death::Pending());
    start(); t+=11s; drop(); t+=6s; net.connected=true; net.peers[2]={};
    TickOffline(); Tick(); // stale task cannot revive, kill, or advance the clock
    assert(IsDown() && nearSeconds(net.sentLeft,73));
    OnRevive({2,1}); assert(player.hp==35 && !IsDown());

    start(); RequestLeave(); drop();
    assert(!IsDown() && !HoldsDeath() && !Wars::Death::Pending() && !player.dead);
    start(); drop(); RequestLeave(); TickOffline();  // cancel a reconnect
    assert(!IsDown() && !HoldsDeath() && !Wars::Death::Pending());
    start(); drop(); Reset(); t+=95s; TickOffline(); net.connected=true; net.peers[2]={}; Tick();
    assert(!IsDown() && !player.dead && !Wars::Death::Pending());  // different save
    start(); player.dead=true; Tick(); player.dead=false; Tick();
    assert(!IsDown() && !Wars::Death::Pending());
    start(); drop(); Bridge("giveup"); TickOffline();
    assert(!IsDown() && player.kills==1);

    start(false); Bridge("respawn"); drop(); TickOffline(); net.connected=true; net.peers[2]={}; Tick();
    assert(IsDown() && travels==0);
    Bridge("respawn"); Tick();
    assert(!IsDown() && travels==1 && player.hp==50);
    start(false); drop(); t+=90s; TickOffline();
    assert(player.kills==1 && travels==0);
    start(false); net.peers.clear(); Bridge("respawn"); Tick();
    assert(IsDown() && !player.dead && player.hp==1);
    t+=90s; Tick(); assert(player.kills==1);
    start(false); t+=90s; Tick();
    assert(!IsDown() && travels==1 && player.hp==50);
    start(false); drop(); net.connected=true; net.target="other"; net.peers[2]={};
    OnRevive({2,1}); Tick();
    assert(!IsDown() && !player.dead && player.hp==1 && travels==0);

    // A crouch already in progress must not cross a disconnect.
    start(); OnRevive({2,1}); OnDowned({2,1,45}); player.sneaking=true; Tick();
    drop(); t+=4s; net.connected=true; net.peers[2]={}; Tick(); assert(net.revives==0);
    OnDowned({2,1,45}); Tick(); t+=3s; Tick(); assert(net.revives==1);

    // The 117 ms heartbeat observed in play must neither restart the crouch nor repeat "IS DOWN".
    namespace hud=RE::SendHUDMessage;
    assert(hud::last=="Revive request sent to player." && net.lastTarget==2);
    const int sent=hud::count;
    t+=117ms; OnDowned({2,1,42}); Tick();
    t+=3s; OnDowned({2,1,39}); Tick();
    assert(hud::count==sent && net.revives==1);
    OnDowned({3,0,0}); assert(hud::count==sent);
    OnDowned({2,0,0}); OnDowned({2,0,0}); Tick();
    assert(hud::count==sent+1 && hud::last=="player is no longer down.");

    // A new down after an up is real. No reply means a full new hold after the deadline,
    // even while the other player continues sending down-state heartbeats.
    OnDowned({2,1,90}); assert(hud::last.starts_with("player IS DOWN!")); Tick();
    t+=3s; Tick(); assert(net.revives==2);
    t+=2s; OnDowned({2,1,85}); Tick();
    t+=1999ms; Tick(); assert(!g_reviving && net.revives==2);
    t+=1ms; Tick(); assert(g_reviving==2 && net.revives==2);
    t+=2999ms; OnDowned({2,1,80}); Tick(); assert(net.revives==2);
    t+=1ms; Tick(); assert(net.revives==3);

    // Waiting for one teammate never blocks another. Leaving clears pending replies.
    net.peers[3]={}; OnDowned({3,1,70}); Tick();
    t+=3s; Tick(); assert(net.revives==4 && net.lastTarget==3);
    drop(); net.connected=true; net.peers[3]={};
    const int left=hud::count;
    OnDowned({3,0,0}); Tick(); assert(hud::count==left);
    OnDowned({3,1,60}); Tick(); assert(g_reviving==3);
    const int beforeUp=hud::count;
    OnDowned({3,0,0}); Tick(); assert(!g_reviving && hud::count==beforeUp);

    start(false,true); assert(!HoldsDeath()); net.peers.clear(); Tick();
    assert(!IsDown() && Wars::Death::died && !player.dead);
    start(false,true); drop(); t+=91s; TickOffline();
    assert(!IsDown() && !player.dead && !Wars::Death::died);
    puts("PASS: downed campaign, network loss, reconnect, reset, revive, guest respawn and Wars");
}
"""
if not __debug__: raise RuntimeError("Run without -O")
if 'VCToolsInstallDir' in os.environ:
    vc=Path(os.environ['VCToolsInstallDir'])
else:
    vswhere=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    vs=subprocess.check_output([vswhere,'-latest','-products','*','-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64','-property','installationPath'],text=True).strip()
    vc=max((Path(vs)/'VC/Tools/MSVC').glob('14.*'),key=lambda p:tuple(map(int,p.name.split('.'))))
sdk=Path(os.environ['ProgramFiles(x86)'])/'Windows Kits/10'
ver=max((p.name for p in (sdk/'Include').glob('10.*') if (sdk/'Lib'/p.name/'um/x64/kernel32.lib').is_file()),key=lambda v:tuple(map(int,v.split('.'))))
with tempfile.TemporaryDirectory(prefix='down-check-',dir=root) as td:
    work=Path(td).resolve()
    assert work.parent==root and not work.is_symlink()
    env=dict(os.environ,TEMP=td,TMP=td,INCLUDE=';'.join(map(str,[vc/'include',*(sdk/'Include'/ver/k for k in ['ucrt','um','shared'])])),LIB=';'.join(map(str,[vc/'lib/x64',*(sdk/'Lib'/ver/k/'x64' for k in ['ucrt','um'])])))
    (work/'test.cpp').write_text(cpp,encoding='utf-8')
    def run(*args):
        subprocess.run(args,cwd=work,env=env,check=True)
    try:
        run(vc/'bin/Hostx64/x64/cl.exe','/nologo','/std:c++20','/EHsc','/utf-8','/MT','test.cpp','/link','/incremental:no')
        run(work/'test.exe')
    finally:
        print('Rebuildable temporary files:',work,[(p.name,p.stat().st_size) for p in work.iterdir()])
