"""Windows/MSVC offline test of the real crash logger. Never opens the player's Documents."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
src = root / "client-ng/src"
if not __debug__:
    raise RuntimeError("Run without -O")
assert 'name = "Coop Relay"' in (src.parent / "xmake.lua").read_text(encoding="utf-8")
startup = (src / "main.cpp").read_text(encoding="utf-8").split("F4SE_PLUGIN_LOAD(", 1)[1]
prepare = startup.index("logReady = F4MP::CrashLog::KeepPreviousLog(a_f4se->GetSaveFolderName())")
init = startup.index("F4SE::Init(")
install = startup.index("F4MP::CrashLog::Install()")
assert prepare < init < install and ".log = logReady" in startup[init:install]

cpp = r"""
#include <Windows.h>
#include <ShlObj.h>
#include <filesystem>
#include <fstream>
#include <format>
#include <iostream>
#include <string>
namespace fs = std::filesystem;

HRESULT TestDocuments(REFKNOWNFOLDERID, DWORD, HANDLE, PWSTR* result) {
    const auto path = fs::current_path().wstring();
    const auto bytes = (path.size() + 1) * sizeof(wchar_t);
    *result = static_cast<PWSTR>(CoTaskMemAlloc(bytes));
    if (!*result) return E_OUTOFMEMORY;
    std::memcpy(*result, path.c_str(), bytes);
    return S_OK;
}
namespace RE {
    struct Main {
        bool quitGame, resetGame;
        static Main* GetSingleton() { return nullptr; }
    };
    struct UI {
        bool GetMenuOpen(const char*) { return false; }
        static UI* GetSingleton() { return nullptr; }
    };
}
namespace F4SE {
    struct Version {
        int major() const { return 1; }
        int minor() const { return 2; }
        int patch() const { return 3; }
        int build() const { return 4; }
    };
    Version GetPluginVersion() { return {}; }
}
namespace REX {
    std::string runtime;
    template<class... T> void INFO(std::format_string<T...> fmt, T&&... args) {
        runtime += std::format(fmt, std::forward<T>(args)...) + "\n";
    }
}
#define SHGetKnownFolderPath TestDocuments
#define SetUnhandledExceptionFilter(fn) nullptr
#define AddVectoredExceptionHandler(order, fn) ((void)0)
#include "sync/CrashLog.cpp"

int checks = 0;
void check(bool ok, const char* label) {
    ++checks;
    if (!ok) { std::cerr << "FAIL: " << label << '\n'; std::exit(1); }
}
std::string read(const fs::path& path) {
    std::ifstream file(path, std::ios::binary);
    return {std::istreambuf_iterator<char>(file), {}};
}
int main() {
    using namespace F4MP::CrashLog;
    const auto dir = fs::current_path() / "My Games/TestProfile/F4SE";
    const auto run = dir / "Coop Relay.log", crash = dir / "FathersFallout.log";
    const auto prev = dir / "Coop Relay-previous.log", report = dir / "FathersFallout-previous.log";
    const auto old = dir / "Coop Relay-previous-2.log", older = dir / "FathersFallout-previous-2.log";
    auto start = [] { return KeepPreviousLog("TestProfile"); };

    check(!KeepPreviousLog("") && !KeepPreviousLog(".."), "reject invalid save folders");
    check(start() && fs::is_directory(dir) && g_path == crash, "first launch in F4SE profile");
    std::ofstream(prev) << "A";
    std::ofstream(report) << "A fault";
    std::ofstream(run) << "B";
    check(start() && read(prev) == "B" && read(old) == "A", "legacy runtime history");
    check(!fs::exists(report) && read(older) == "A fault", "clean launch has no borrowed report");

    Install();
    std::ofstream(run) << REX::runtime;
    EXCEPTION_RECORD er{};
    er.ExceptionAddress = reinterpret_cast<void*>(&TestDocuments);
    er.ExceptionCode = EXCEPTION_ACCESS_VIOLATION;
    er.NumberParameters = 2;
    er.ExceptionInformation[1] = 0x20;
    CONTEXT ctx{};
    EXCEPTION_POINTERS ep{&er, &ctx};
    OnException(&ep);
    OnCrash(&ep);
    const auto fault = read(crash);
    check(REX::runtime.find("session=") != std::string::npos &&
          REX::runtime.find("build=1.2.3.4") != std::string::npos, "runtime session and build");
    check(fault.find(g_session) != std::string::npos && REX::runtime.find(g_session) != std::string::npos &&
          fault.find("date=") != std::string::npos, "report matches runtime with local date");
    check(fault.find("GAME CRASHED") != std::string::npos &&
          fault.find("reading address 0x20") != std::string::npos, "first chance followed by fatal marker");

    for (const auto& file : {run, crash, prev, older}) {
        const auto lock = CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
            OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        check(lock != INVALID_HANDLE_VALUE, "hold open without delete sharing");
        check(!start() && !g_path[0], "locked evidence disables destructive init");
        CloseHandle(lock);
        check(read(crash) == fault && read(prev) == "B" && read(older) == "A fault" && read(old) == "A" &&
              read(run).find(g_session) != std::string::npos, "no partial rotation");
    }

    check(start() && read(prev).find(g_session) != std::string::npos && read(report) == fault &&
          read(old) == "B" && !fs::exists(older), "first restart keeps matching files");
    check(start() && read(report) == fault && read(old) == "B", "no new files leaves history alone");
    std::ofstream(run) << "D";
    check(start() && read(prev) == "D" && !fs::exists(report) && read(older) == fault &&
          read(old).find(g_session) != std::string::npos, "second restart retains both");
    std::ofstream(run) << "E";
    check(start() && read(prev) == "E" && read(old) == "D" && !fs::exists(older) && !fs::exists(report),
          "third restart expires matching files");
    std::ofstream(crash) << "only report";
    check(start() && read(report) == "only report" && !fs::exists(prev), "missing runtime never borrows a file");
    std::cout << checks << " crash log checks passed\n";
}
"""

if "VCToolsInstallDir" in os.environ:
    vc = Path(os.environ["VCToolsInstallDir"])
else:
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    vs = subprocess.check_output([vswhere, "-latest", "-products", "*", "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"], text=True).strip()
    vc = max((Path(vs) / "VC/Tools/MSVC").glob("14.*"), key=lambda p: tuple(map(int, p.name.split("."))))
sdk = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10"
ver = max((p.name for p in (sdk / "Include").glob("10.*") if (sdk / "Lib" / p.name / "um/x64/kernel32.lib").is_file()),
          key=lambda v: tuple(map(int, v.split("."))))
with tempfile.TemporaryDirectory(prefix="log-check-", dir=root) as td:
    work = Path(td).resolve()
    assert work.parent == root and not work.is_symlink()
    env = dict(os.environ, TEMP=td, TMP=td,
               INCLUDE=";".join(map(str, [vc / "include", *(sdk / "Include" / ver / k for k in ["ucrt","um","shared"])])),
               LIB=";".join(map(str, [vc / "lib/x64", *(sdk / "Lib" / ver / k / "x64" for k in ["ucrt","um"])])))
    (work / "pch.h").touch()
    (work / "test.cpp").write_text(cpp, encoding="utf-8")
    try:
        subprocess.run([vc / "bin/Hostx64/x64/cl.exe", "/nologo", "/std:c++20", "/EHsc", "/utf-8", "/MT",
                        "/I", work, "/I", src, "test.cpp", "/link", "ole32.lib", "uuid.lib", "/incremental:no"],
                       cwd=work, env=env, check=True)
        subprocess.run([work / "test.exe"], cwd=work, env=env, check=True)
    finally:
        print("Rebuildable test bytes in", work, sum(p.stat().st_size for p in work.rglob("*") if p.is_file()))
