"""Exercise both quest preferences through the F1 controls and real Windows INI calls."""
from msvc_check import root, run_check

src = (root / "client-ng/src/main.cpp").read_text(encoding="utf-8")
start = src.index("static void LoadQuestSettings()")
settings = src[start:src.index("// Remember connection choices", start)]
start = src.index('if (ImGuiMCP::Checkbox("Quests"')
controls = src[start:src.index('ImGuiMCP::Checkbox("Send my own quest', start)]
plugin = src[src.index("F4SE_PLUGIN_LOAD("):]
assert plugin.index("F4MP::LoadQuestSettings();") < plugin.index("RegisterListener(")

cpp = r"""
#include <windows.h>
#include <cassert>
#include <cstdio>
#include <string>
namespace REX {
    template<class... T> void INFO(T...) {}
    template<class... T> void WARN(T...) {}
}
namespace Coop {
    struct Settings { bool quests=true, questCatchUp=true; } state;
    auto& GetSettings() { return state; }
}
namespace ImGuiMCP {
    bool* clicked=nullptr;
    bool Checkbox(const char*, bool* value) {
        if (value != clicked) return false;
        *value=!*value;
        return true;
    }
}
int warnings=0;
void Notify(std::string) { ++warnings; }
std::string path;
std::string IniPath() { return path; }
""" + settings + r"""
void draw(bool* clicked) {
    ImGuiMCP::clicked=clicked;
    auto& cs=Coop::GetSettings();
""" + controls + r"""
}
int main() {
    // msvc_check runs this binary inside its own disposable working directory.
    char dir[MAX_PATH]{};
    const auto n=GetCurrentDirectoryA(MAX_PATH,dir);
    assert(n && n<MAX_PATH);
    path=std::string(dir)+"\\preferences.ini";
    auto& cs=Coop::GetSettings();
    auto restart=[&](bool quests, bool catchUp) {
        cs={};
        LoadQuestSettings();
        assert(cs.quests==quests && cs.questCatchUp==catchUp);
    };
    restart(true,true);
    draw(nullptr);
    assert(GetFileAttributesA(path.c_str())==INVALID_FILE_ATTRIBUTES);
    assert(WritePrivateProfileStringA("Sync","RealTimeVATS","0",path.c_str()));
    draw(&cs.quests);
    restart(false,true);
    draw(&cs.questCatchUp);
    assert(WritePrivateProfileStringA("Connect","AutoConnect","1",path.c_str()));
    restart(false,false);
    draw(&cs.quests);
    restart(true,false);
    draw(&cs.questCatchUp);
    restart(true,true);
    assert(!warnings && GetPrivateProfileIntA("Sync","RealTimeVATS",1,path.c_str())==0);
    assert(GetPrivateProfileIntA("Connect","AutoConnect",0,path.c_str())==1);
    // A file cannot hold a subdirectory. A failed write still changes this session.
    path+="\\missing.ini";
    draw(&cs.quests);
    assert(!cs.quests && cs.questCatchUp && warnings==1);
    std::puts("Quest preferences: defaults, F1 toggles, reload and write failure passed");
}
"""
run_check(cpp, "quest-settings-")
