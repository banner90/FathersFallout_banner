// FathersFallout - online co-op for Fallout 4
// Copyright (C) 2026 FatherLamb. Licensed under the GNU GPL v3 with additional terms: see LICENSE
// and NOTICE ("FathersFallout" and "FatherLamb" are reserved names; modified versions must be renamed).

#include "pch.h"
#include "sync/CrashLog.h"

#include <Windows.h>
#include <ShlObj.h>
#include <cstdio>
#include <cwchar>
#include <algorithm>
#include <atomic>
#include <iterator>
#include <filesystem>
#include <memory>

namespace F4MP::CrashLog
{
    namespace
    {
        wchar_t g_path[MAX_PATH]{};
        char g_session[128]{};  // formatted once after Init, never call the logger or F4SE from Report
        LPTOP_LEVEL_EXCEPTION_FILTER g_previous = nullptr;
        std::atomic<bool> g_inside{ false };
        DWORD g_mainThread = 0;
        // Compare the record, since nullptr is a real fault address for a null call.
        std::atomic<const EXCEPTION_RECORD*> g_lastReported{ nullptr };
        std::atomic<bool> g_closing{ false };      // the game was seen quitting (Main::quitGame / resetGame)
        std::atomic<ULONGLONG> g_menuSaveAt{ 0 };  // GetTickCount64 of the last save made with the pause menu open

        // Quitting to the desktop faults inside the game's own teardown on many PCs (Fallout4.exe+0x4CB273 on the
        // main thread right after the exit save, or in the CRT exit path): every player's log ended in GAME CRASHED.
        // Main::quitGame is set when the player picks Quit and stays set through the teardown.
        // Quit to the main menu sets resetGame instead. Seen in testing: a guest picked Quit in the pause menu,
        // the game saved and faulted 20 ms later in GFx::Value::ObjectRelease (menus being torn down) before
        // either flag was seen: a fault within 3 s of a save made from the pause menu counts as quitting too.
        bool GameClosing()
        {
            if (g_closing.load()) return true;
            if (const auto at = g_menuSaveAt.load(); at && GetTickCount64() - at < 3000) return true;
            auto* main = RE::Main::GetSingleton();
            if (!main || IsBadReadPtr(main, sizeof(RE::Main))) return false;
            return main->quitGame || main->resetGame;
        }

        // No allocation, no logger locks (the crash may have happened inside either): plain WriteFile.
        void Write(HANDLE f, const char* text)
        {
            DWORD n = 0;
            WriteFile(f, text, static_cast<DWORD>(std::strlen(text)), &n, nullptr);
        }

        // "Fallout4.exe+0x1A2B3C" for an address, or the raw address outside every module.
        bool Describe(uint64_t addr, char* out, size_t size)
        {
            HMODULE mod = nullptr;
            char path[MAX_PATH]{};
            if (addr && GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                    reinterpret_cast<LPCSTR>(addr), &mod) && mod && GetModuleFileNameA(mod, path, MAX_PATH)) {
                const char* name = std::strrchr(path, '\\');
                name = name ? name + 1 : path;
                std::snprintf(out, size, "%s+0x%llX", name, static_cast<unsigned long long>(addr - reinterpret_cast<uint64_t>(mod)));
                return true;
            }
            std::snprintf(out, size, "0x%llX", static_cast<unsigned long long>(addr));
            return false;
        }

        // Stay on the faulting thread's current committed stack region. Never dereference a
        // possibly corrupt RSP directly or read into a guard page, even at a region boundary.
        SIZE_T ReadStackWords(DWORD64 rsp, DWORD64* words, SIZE_T capacity)
        {
            ULONG_PTR low = 0, high = 0;
            GetCurrentThreadStackLimits(&low, &high);
            if (rsp < low || rsp >= high || rsp % sizeof(DWORD64)) return 0;
            auto* ptr = reinterpret_cast<const void*>(rsp);
            MEMORY_BASIC_INFORMATION region{};
            if (!VirtualQuery(ptr, &region, sizeof(region)) || region.State != MEM_COMMIT ||
                (region.Protect & (PAGE_GUARD | PAGE_NOACCESS))) return 0;
            const auto end = reinterpret_cast<ULONG_PTR>(region.BaseAddress) + region.RegionSize;
            const auto bytes = (std::min)({ high - rsp, end - rsp, capacity * sizeof(DWORD64) });
            SIZE_T copied = 0;
            if (!bytes || !ReadProcessMemory(GetCurrentProcess(), ptr, words, bytes, &copied)) return 0;
            return copied / sizeof(DWORD64);
        }

        // A null call may have pushed a return address. Stack words can also be stale pointers
        // or data. Only name executable image addresses and never unwind from a guessed RIP.
        void ReportNullCall(HANDLE f, DWORD64 rsp)
        {
            DWORD64 words[16]{};
            const auto count = ReadStackWords(rsp, words, std::size(words));
            int reported = 0;
            for (SIZE_T i = 0; i < count && reported < 4; ++i) {
                MEMORY_BASIC_INFORMATION page{};
                if (!words[i] || !VirtualQuery(reinterpret_cast<const void*>(words[i]), &page, sizeof(page)) ||
                    page.State != MEM_COMMIT || page.Type != MEM_IMAGE || (page.Protect & PAGE_GUARD) ||
                    !(page.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY))) continue;
                char line[512], where[300];
                if (!Describe(words[i], where, sizeof(where))) continue;
                std::snprintf(line, sizeof(line), "[CRASH]   RSP+0x%llX possible return (unverified) %s\r\n",
                    static_cast<unsigned long long>(i * sizeof(DWORD64)), where);
                Write(f, line);
                ++reported;
            }
            if (!reported) Write(f, "[CRASH]   no return candidates in available stack sample\r\n");
        }

        // Writes the exception, its registers and the crashed thread's stack to the end of the log.
        bool Report(EXCEPTION_POINTERS* ep, const char* title)
        {
            if (!ep || !ep->ExceptionRecord || !ep->ContextRecord || !g_path[0]) return false;
            HANDLE f = CreateFileW(g_path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
            if (f == INVALID_HANDLE_VALUE) return false;
            char line[512], where[300];
            SYSTEMTIME t;
            GetLocalTime(&t);
            const auto* er = ep->ExceptionRecord;
            Describe(reinterpret_cast<uint64_t>(er->ExceptionAddress), where, sizeof(where));
            std::snprintf(line, sizeof(line),
                "\r\n[%02d:%02d:%02d.%03d] [CRASH] ===== %s =====\r\n"
                "[CRASH] exception 0x%08lX at %s (thread %lu%s)\r\n",
                t.wHour, t.wMinute, t.wSecond, t.wMilliseconds, title, er->ExceptionCode, where, GetCurrentThreadId(),
                GetCurrentThreadId() == g_mainThread ? ", main thread" : "");
            Write(f, line);
            std::snprintf(line, sizeof(line), "[CRASH] %s date=%04d-%02d-%02d (local)\r\n",
                g_session, t.wYear, t.wMonth, t.wDay);
            Write(f, line);
            if (er->ExceptionCode == EXCEPTION_ACCESS_VIOLATION && er->NumberParameters >= 2) {
                std::snprintf(line, sizeof(line), "[CRASH] %s address 0x%llX\r\n",
                    er->ExceptionInformation[0] == 0 ? "reading" : er->ExceptionInformation[0] == 1 ? "writing" : "executing",
                    static_cast<unsigned long long>(er->ExceptionInformation[1]));
                Write(f, line);
            }
            const auto& c = *ep->ContextRecord;
            std::snprintf(line, sizeof(line), "[CRASH] RAX %llX RBX %llX RCX %llX RDX %llX RSI %llX RDI %llX RSP %llX\r\n",
                c.Rax, c.Rbx, c.Rcx, c.Rdx, c.Rsi, c.Rdi, c.Rsp);
            Write(f, line);

            if (!c.Rip && er->ExceptionCode == EXCEPTION_ACCESS_VIOLATION && er->NumberParameters >= 2 &&
                er->ExceptionInformation[0] == 8 && !er->ExceptionInformation[1]) {
                ReportNullCall(f, c.Rsp);
            }

            // Unwind the crashed thread's own stack from its context.
            CONTEXT ctx = c;
            for (int i = 0; i < 32 && ctx.Rip; ++i) {
                Describe(ctx.Rip, where, sizeof(where));
                std::snprintf(line, sizeof(line), "[CRASH]   #%02d %s\r\n", i, where);
                Write(f, line);
                DWORD64 base = 0;
                auto* fn = RtlLookupFunctionEntry(ctx.Rip, &base, nullptr);
                if (!fn) {   // a leaf function: the return address is on top of the stack
                    if (!ReadStackWords(ctx.Rsp, &ctx.Rip, 1)) break;
                    ctx.Rsp += 8;
                    continue;
                }
                void* handlerData = nullptr;
                DWORD64 frame = 0;
                RtlVirtualUnwind(UNW_FLAG_NHANDLER, base, ctx.Rip, fn, &ctx, &handlerData, &frame, nullptr);
            }
            Write(f, GameClosing() ? "[CRASH] ===== no need to report this one =====\r\n"
                                   : "[CRASH] ===== please send this log (launcher: SHARE LOG) =====\r\n");
            FlushFileBuffers(f);
            CloseHandle(f);
            return true;
        }

        LONG WINAPI OnCrash(EXCEPTION_POINTERS* ep)
        {
            // Another handler that chained to us can call back in here: don't loop.
            if (g_inside.exchange(true)) return EXCEPTION_CONTINUE_SEARCH;
            if (ep && ep->ExceptionRecord && ep->ExceptionRecord == g_lastReported.load() && g_path[0]) {
                // Already written in full by OnException a moment ago: just say it was fatal.
                HANDLE f = CreateFileW(g_path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                    OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
                if (f != INVALID_HANDLE_VALUE) {
                    Write(f, GameClosing() ? "[CRASH] ===== GAME CLOSED (the error above happened while quitting, not during play) =====\r\n"
                                           : "[CRASH] ===== GAME CRASHED (the exception above) =====\r\n");
                    FlushFileBuffers(f);
                    CloseHandle(f);
                }
            } else {
                Report(ep, GameClosing() ? "GAME CLOSED (error while quitting, not during play)" : "GAME CRASHED");
            }
            return g_previous ? g_previous(ep) : EXCEPTION_CONTINUE_SEARCH;
        }

        // Sees every exception before the game's own handlers do. The two player crash reports of
        // Update 22/23 had no crash lines at all: something replaced or bypassed the unhandled-exception
        // filter. Only the kinds that crash a game are written, and only the first few: the game may
        // handle one itself and carry on, so these are marked that way.
        std::atomic<int> g_firstChance{ 0 };

        LONG CALLBACK OnException(EXCEPTION_POINTERS* ep)
        {
            if (!ep || !ep->ExceptionRecord) return EXCEPTION_CONTINUE_SEARCH;
            switch (ep->ExceptionRecord->ExceptionCode) {
            case EXCEPTION_ACCESS_VIOLATION:
            case EXCEPTION_ILLEGAL_INSTRUCTION:
            case EXCEPTION_PRIV_INSTRUCTION:
            case EXCEPTION_STACK_OVERFLOW:
            case EXCEPTION_INT_DIVIDE_BY_ZERO:
            case EXCEPTION_IN_PAGE_ERROR:
            case 0xC0000374:   // heap corruption
            case 0xC0000409:   // stack buffer overrun (__fastfail)
                break;
            default:
                return EXCEPTION_CONTINUE_SEARCH;
            }
            g_lastReported = nullptr;
            if (g_firstChance.fetch_add(1) < 3 &&
                Report(ep, GameClosing() ? "ERROR WHILE QUITTING (harmless: the game was already closing)"
                                         : "EXCEPTION (the game may still handle it)")) {
                g_lastReported = ep->ExceptionRecord;
            }
            return EXCEPTION_CONTINUE_SEARCH;
        }

        namespace fs = std::filesystem;

        // Check both histories before moving either one. A log viewer may still have
        // a handle open without FILE_SHARE_DELETE. Never truncate that session.
        bool CanRotate(const fs::path& path)
        {
            const DWORD attrs = GetFileAttributesW(path.c_str());
            if (attrs == INVALID_FILE_ATTRIBUTES) return GetLastError() == ERROR_FILE_NOT_FOUND;
            if (attrs & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_REPARSE_POINT)) return false;
            const auto file = CreateFileW(path.c_str(), DELETE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
            if (file == INVALID_HANDLE_VALUE) return false;
            CloseHandle(file);
            return true;
        }

        bool Rotate(const fs::path& current, const fs::path& previous, const fs::path& older)
        {
            if (fs::exists(previous)) {
                if (!MoveFileExW(previous.c_str(), older.c_str(), MOVEFILE_REPLACE_EXISTING)) return false;
            } else if (fs::exists(older) && !DeleteFileW(older.c_str())) {
                // A clean session has no crash file. Retire its expired predecessor too.
                return false;
            }
            return !fs::exists(current) || MoveFileExW(current.c_str(), previous.c_str(), MOVEFILE_REPLACE_EXISTING);
        }
    }

    bool KeepPreviousLog(std::string_view saveFolder) noexcept
    {
        g_path[0] = 0;
        try {
            // Match CommonLib's API::InitLog. Its global accessors are not populated yet.
            if (saveFolder.empty() || saveFolder == "." || saveFolder == ".." ||
                saveFolder.find_first_of("\\/:") != std::string_view::npos) return false;
            PWSTR docs = nullptr;
            const auto result = SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &docs);
            std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> owner(docs, CoTaskMemFree);
            if (FAILED(result) || !docs) return false;

            const auto dir = fs::path(docs) / L"My Games" / saveFolder / L"F4SE";
            const auto run = dir / L"Coop Relay.log";
            const auto crash = dir / L"FathersFallout.log";
            const auto prevRun = dir / L"Coop Relay-previous.log";
            const auto prevCrash = dir / L"FathersFallout-previous.log";
            const auto oldRun = dir / L"Coop Relay-previous-2.log";
            const auto oldCrash = dir / L"FathersFallout-previous-2.log";
            if (oldCrash.native().size() >= MAX_PATH) return false;
            fs::create_directories(dir);
            if (fs::exists(run) || fs::exists(crash)) {
                for (const auto* path : { &run, &crash, &prevRun, &prevCrash, &oldRun, &oldCrash }) {
                    if (!CanRotate(*path)) return false;
                }
                if (!Rotate(run, prevRun, oldRun) || !Rotate(crash, prevCrash, oldCrash)) return false;
            }
            std::wcscpy(g_path, crash.c_str());
            return true;
        } catch (...) {
            // Directory lookup/rotation is optional. Never let a filesystem error abort plugin load.
            return false;
        }
    }

    void Install()
    {
        if (!g_path[0]) return;
        g_mainThread = GetCurrentThreadId();
        SYSTEMTIME t{};
        GetLocalTime(&t);
        const auto v = F4SE::GetPluginVersion();
        std::snprintf(g_session, sizeof(g_session),
            "session=%04d%02d%02d-%02d%02d%02d-%03d-%lu build=%d.%d.%d.%d",
            t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, t.wMilliseconds, GetCurrentProcessId(),
            v.major(), v.minor(), v.patch(), v.build());
        REX::INFO("[FathersFallout] {} (local start)", g_session);
        g_previous = SetUnhandledExceptionFilter(OnCrash);
        AddVectoredExceptionHandler(1, OnException);
        REX::INFO("[FathersFallout] crash logger installed{}", g_previous ? " (chained to an earlier crash handler)" : "");
    }

    void NoteFrame()
    {
        if (g_closing.load()) return;
        if (auto* main = RE::Main::GetSingleton(); main && (main->quitGame || main->resetGame)) {
            g_closing = true;
            REX::INFO("[FathersFallout] game is closing ({})", main->quitGame ? "quit" : "quit to main menu");
        }
    }

    void NoteSave()
    {
        auto* ui = RE::UI::GetSingleton();
        if (ui && ui->GetMenuOpen("PauseMenu")) g_menuSaveAt = GetTickCount64();
    }

    void NoteGameLoaded()
    {
        g_closing = false;   // back from the main menu into a game: a later fault is a crash again
        g_menuSaveAt = 0;
    }

    void Reassert()
    {
        if (!g_path[0]) return;
        const auto current = SetUnhandledExceptionFilter(OnCrash);
        if (current == OnCrash) return;
        g_previous = current;   // whoever took over still runs after us
        REX::INFO("[FathersFallout] crash logger put back in front (another crash handler had replaced it)");
    }
}
