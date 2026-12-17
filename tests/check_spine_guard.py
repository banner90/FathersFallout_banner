"""Exercise the production animation hook with a tracked body and a counted scene tree."""
from pathlib import Path

from msvc_check import run_check

src = Path(__file__).resolve().parents[1] / "client-ng/src"
hook = (src / "sync/AimHook.cpp").read_text(encoding="utf-8")


def part(start, end):
    begin = hook.index(start)
    return hook[begin:hook.index(end, begin)]


cpp = r"""
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <string_view>

int animationCalls, sceneReads, boneLookups, extraPasses, probes, warnings;
float lastDelta;
namespace REX {
    void INFO(std::string_view fmt, auto&&...) {
        if (fmt.find("animation step") != fmt.npos) ++probes;
    }
    void WARN(std::string_view, auto&&...) { ++warnings; }
}
namespace RE {
    using BSFixedString = const char*;
    struct NiUpdateData {};
    struct NiPoint3 { float x, y, z; };
    // The test counts accesses, not the pose's rotation math.
    struct NiMatrix3 {
        struct { float x, y, z, w; } entry[3]{{1,0,0}, {0,1,0}, {0,0,1}};
        NiMatrix3 Transpose() const { return {}; }
        NiMatrix3 operator*(const NiMatrix3&) const { return {}; }
    };
    struct NiAVObject {
        NiAVObject* parent{};
        struct { NiMatrix3 rotate; } world, local;
        NiAVObject* GetObjectByName(BSFixedString) { ++boneLookups; return this; }
        void UpdateDownwardPass(NiUpdateData&, int) { ++extraPasses; }
    };
    struct TESObjectREFR {
        struct { NiPoint3 angle; } data{};
        NiAVObject tree;
        uint32_t GetFormID() const { return 0xff001111; }
        NiAVObject* Get3D() { ++sceneReads; return &tree; }
        template<class T> T* As() { return static_cast<T*>(this); }
    };
    struct Actor : TESObjectREFR { bool GetWeaponMagicDrawn() const { return true; } };
}
""" + part("        struct Slot\n", "        std::atomic<int> g_logged") + part(
    "        Slot* Find(", "        void AddVelocityHook("
) + part("        using UpdAnim_t", "        bool PatchSlot(") + part(
    "    void ProbeDelta(", "    unsigned PatchedClasses("
) + r"""
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "line %d: %s\n", __LINE__, #x); return 1; } } while (false)
int main() {
    RE::Actor actor;
    g_origUpdAnim = [](RE::TESObjectREFR*, float delta) { ++animationCalls; lastDelta = delta; };
    SetBodyAim(&actor, 1.f, 0.6f);
    CHECK(Find(&actor) && Find(&actor)->pitch.load() == 0.6f);
    ProbeDelta(actor.GetFormID());
    // With a valid registered body, drawn weapon and nonzero pitch, the old default
    // entered the scene pass. Probing should still work while the extra pose is off.
    for (int i = 0; i < 31; ++i) UpdateAnimationHook(&actor, 0.02f);
    CHECK(animationCalls == 31 && lastDelta == 0.02f && probes == 2);
    CHECK(sceneReads == 0 && boneLookups == 0 && extraPasses == 0);
    ProbeDelta(0);
    // Only the explicit debug control may opt in. Turning it off takes effect
    // even though the old pose has nonzero bend left to smooth out.
    SetSpine(2, 1.f);
    UpdateAnimationHook(&actor, 0.03f);
    CHECK(animationCalls == 32 && lastDelta == 0.03f && warnings == 1);
    CHECK(sceneReads == 1 && boneLookups == 3 && extraPasses == 1);
    SetSpine(0, 1.f);
    UpdateAnimationHook(&actor, 0.04f);
    CHECK(animationCalls == 33 && lastDelta == 0.04f && probes == 2);
    CHECK(sceneReads == 1 && boneLookups == 3 && extraPasses == 1);
    SetSpine(1, 1.f);
    UpdateAnimationHook(&actor, 0.05f);
    CHECK(animationCalls == 34 && sceneReads == 2 && extraPasses == 2 && warnings == 2);
    SetSpine(-1, 1.f);
    UpdateAnimationHook(&actor, 0.06f);
    CHECK(animationCalls == 35 && sceneReads == 2 && extraPasses == 2 && warnings == 2);
    std::puts("Spine guard: native animation, probe, default off and explicit debug control passed");
}
"""
run_check(cpp, "spine-guard-")
