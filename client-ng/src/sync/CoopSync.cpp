// FathersFallout - online co-op for Fallout 4
// Copyright (C) 2026 FatherLamb. Licensed under the GNU GPL v3 with additional terms: see LICENSE
// and NOTICE ("FathersFallout" and "FatherLamb" are reserved names; modified versions must be renamed).

#include "pch.h"
#include "sync/Wars.h"
#include "sync/WarsCamps.h"
#include "sync/WarsClaims.h"
#include "sync/WarsTeams.h"
#include "sync/WarsVoice.h"
#include "sync/WarsSquads.h"
#include "sync/CoopSync.h"
#include "sync/NpcLife.h"
#include "sync/GraphOverride.h"
#include "sync/PlayerEvents.h"
#include "network/NetworkClient.h"
#include "sync/Appearance.h"
#include "sync/Explosions.h"
#include "sync/DynamicActors.h"
#include "sync/Authority.h"
#include "sync/LoadOrder.h"
#include "sync/Range.h"
#include "sync/Workshop.h"
#include "sync/Activity.h"
#include "sync/CallHooks.h"
#include "sync/Voice.h"
#include "sync/WorldPause.h"
#include "sync/Dialogue.h"
#include "sync/Downed.h"
#include "sync/WarsMyCamp.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cctype>
#include <cstring>
#include <deque>
#include <functional>
#include <mutex>
#include <format>
#include <initializer_list>
#include <string>
#include <unordered_map>
#include <unordered_set>

namespace F4MP::Coop
{
    using namespace Network;
    using Clock = std::chrono::steady_clock;

    namespace
    {
        constexpr uint32_t kPlayerRefId = 0x14;
        constexpr uint32_t kDynamicFormIdStart = 0xFF000000;  // runtime refs: IDs differ per machine
        // CoopPlayerDamageMsg::byNpc: 0 = PvP, 1 = an NPC (0.19 games), else the NPC's FormID in the sender's game.
        constexpr uint32_t kNpcCauseMin = 0x800;

        Settings g_settings;
        Stats g_stats;

        // ---------- helpers ----------

        template <class T>
        void Send(MessageType type, const T& msg)
        {
            NetworkClient::GetInstance().SendPacket(type, &msg, sizeof(T));
            g_stats.sent++;
        }

        template <class T>
        const T* As(const CoopInboxItem& item)
        {
            return item.payload.size() >= sizeof(T) ? reinterpret_cast<const T*>(item.payload.data()) : nullptr;
        }

        template <class T>
        T* LookupForm(uint32_t formId)
        {
            auto* form = formId ? RE::TESForm::GetFormByID(formId) : nullptr;
            return form ? form->As<T>() : nullptr;
        }

        // The object mods attached to an item reference (its instance data), for sending.
        uint8_t ReadInstanceMods(const RE::BGSObjectInstanceExtra* inst, CoopModEntry* out)
        {
            if (!inst || !inst->values) return 0;
            uint8_t n = 0;
            for (auto& d : inst->GetIndexData()) {
                if (n >= kMaxItemMods) break;
                if (d.disabled || !d.objectID) continue;
                out[n++] = { d.objectID, d.index, d.rank, {} };
            }
            return n;
        }

        uint8_t ReadMods(const RE::ExtraDataList* extra, CoopModEntry* out)
        {
            return extra ? ReadInstanceMods(extra->GetByType<RE::BGSObjectInstanceExtra>(), out) : 0;
        }

        // Puts the sender's mods on our copy (it was created with the base object's defaults).
        void ApplyMods(RE::TESObjectREFR* ref, const CoopModEntry* mods, uint8_t count)
        {
            if (!ref || !count) return;
            int ok = 0;
            for (uint8_t i = 0; i < std::min<uint8_t>(count, kMaxItemMods); ++i) {
                auto* mod = LookupForm<RE::BGSMod::Attachment::Mod>(mods[i].modFormId);
                if (mod && RE::BGSObjectInstanceExtra::AttachModToReference(*ref, *mod, mods[i].index, mods[i].rank)) ++ok;
            }
            REX::INFO("[Coop] copy {:#x}: {}/{} mods attached", ref->GetFormID(), ok, count);
        }

        RE::ActorValueInfo* HealthAV()
        {
            auto* avs = RE::ActorValue::GetSingleton();
            return avs ? avs->health : nullptr;
        }

        bool IsSyncableRef(uint32_t formId)
        {
            return formId != 0 && formId != kPlayerRefId && formId < kDynamicFormIdStart &&
                   GetPlayerIdForBody(formId) == 0;
        }

        // A container/corpse as every game can name it: plugin references by FormID (owner 0); a spawned
        // actor's corpse (runtime FormIDs differ per game) by the game that spawned it + its FormID there.
        // Without this, random encounters' corpses weren't synced at all: both players looted everything.
        bool NameRef(uint32_t localFid, uint32_t& owner, uint32_t& ref)
        {
            if (IsSyncableRef(localFid)) { owner = 0; ref = localFid; return true; }
            if (localFid < kDynamicFormIdStart || GetPlayerIdForBody(localFid)) return false;
            if (DynamicActors::OwnerOf(localFid, owner, ref)) return true;
            // A chest built at a settlement: each game has its own copy, so it's named like the build
            // (Update 21 test: neither player saw what the other stored in settlement containers).
            if (Workshop::BuildKey(LookupForm<RE::TESObjectREFR>(localFid), owner, ref)) return true;
            auto* a = LookupForm<RE::Actor>(localFid);   // one of OUR spawns (announced as ours)
            if (!a) return false;
            owner = NetworkClient::GetInstance().GetPlayerId();
            ref = localFid;
            return true;
        }

        RE::TESObjectREFR* ResolveRef(uint32_t owner, uint32_t ref)
        {
            if (owner == 0) return LookupForm<RE::TESObjectREFR>(ref);
            if (const uint32_t built = Workshop::LocalBuild(owner, ref)) return LookupForm<RE::TESObjectREFR>(built);
            if (owner == NetworkClient::GetInstance().GetPlayerId()) return LookupForm<RE::TESObjectREFR>(ref);
            return DynamicActors::Resolve(owner, ref);
        }

        // Base FormIDs of equipped weapons and armor, sorted.
        std::vector<uint32_t> CollectEquipped(RE::TESObjectREFR* ref)
        {
            std::vector<uint32_t> out;
            auto* inv = ref ? ref->inventoryList : nullptr;
            if (!inv) return out;
            for (auto& item : inv->data) {
                if (!item.object) continue;
                const auto type = item.object->GetFormType();
                if (type != RE::ENUM_FORM_ID::kWEAP && type != RE::ENUM_FORM_ID::kARMO) continue;
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get()) {
                    if (s->IsEquipped()) {
                        out.push_back(item.object->GetFormID());
                        break;
                    }
                }
            }
            std::sort(out.begin(), out.end());
            out.erase(std::unique(out.begin(), out.end()), out.end());
            return out;
        }

        std::unordered_map<uint32_t, int32_t> CollectContents(RE::TESObjectREFR* ref)
        {
            std::unordered_map<uint32_t, int32_t> out;
            auto* inv = ref ? ref->inventoryList : nullptr;
            if (!inv) return out;
            for (auto& item : inv->data) {
                if (!item.object) continue;
                int32_t n = 0;
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get()) n += static_cast<int32_t>(s->count);
                if (n > 0) out[item.object->GetFormID()] += n;
            }
            return out;
        }

        void AddItems(RE::TESObjectREFR* container, RE::TESBoundObject* obj, int32_t count)
        {
            container->AddObjectToContainer(obj, nullptr, count, nullptr, RE::ITEM_REMOVE_REASON::kNone);
        }

        // One item with the sender's mods, straight into a container: a fresh stack whose instance data
        // carries them (a modded gun put in a box came out as the plain base gun on the other side).
        bool AddModdedItem(RE::TESObjectREFR* container, RE::TESBoundObject* obj, const CoopModEntry* mods, uint8_t count)
        {
            RE::BSTSmartPointer<RE::ExtraDataList> list{ new RE::ExtraDataList() };
            auto* inst = new RE::BGSObjectInstanceExtra();
            int ok = 0;
            for (uint8_t i = 0; i < std::min<uint8_t>(count, static_cast<uint8_t>(kMaxItemMods)); ++i)
                if (auto* mod = LookupForm<RE::BGSMod::Attachment::Mod>(mods[i].modFormId)) {
                    inst->AddMod(*mod, mods[i].index, mods[i].rank, false);
                    ++ok;
                }
            if (!ok) { delete inst; return false; }
            list->AddExtra(inst);
            container->AddObjectToContainer(obj, list, 1, nullptr, RE::ITEM_REMOVE_REASON::kNone);
            return true;
        }

        // The mods on the stack that just moved into a container. The event's unique ID is 0 for the
        // player's items (seen in game), so: the event's stack when it names one, else the first stack of
        // that item we haven't reported yet (two pipe pistols put in one after another are two stacks).
        std::unordered_map<uint64_t, std::unordered_set<const RE::ExtraDataList*>> g_reportedStacks;   // (container, item)

        uint8_t ReadMovedStackMods(RE::TESObjectREFR* container, uint32_t baseId, uint16_t uniqueId, CoopModEntry* out)
        {
            auto* inv = container ? container->inventoryList : nullptr;
            if (!inv) return 0;
            auto& reported = g_reportedStacks[(static_cast<uint64_t>(container->GetFormID()) << 32) | baseId];
            for (auto& item : inv->data) {
                if (!item.object || item.object->GetFormID() != baseId) continue;
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get()) {
                    auto* uid = s->extra ? s->extra->GetByType<RE::ExtraUniqueID>() : nullptr;
                    if (uniqueId && uid && uid->uniqueID == uniqueId) return ReadMods(s->extra.get(), out);
                }
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get())
                    if (s->extra && reported.insert(s->extra.get()).second) return ReadMods(s->extra.get(), out);
            }
            return 0;
        }

        // An armor with the power armor keyword: the frame item and the pieces that go on it.
        bool IsPowerArmorItem(RE::TESForm* f)
        {
            auto* armo = f ? f->As<RE::TESObjectARMO>() : nullptr;
            auto* kw = RE::PowerArmor::GetArmorKeyword();
            return armo && kw && static_cast<RE::BGSKeywordForm*>(armo)->HasKeyword(kw);
        }

        void RemoveItems(RE::TESObjectREFR* container, RE::TESBoundObject* obj, int32_t count)
        {
            RE::TESObjectREFR::RemoveItemData data(obj, count);  // no otherContainer: item is destroyed
            container->RemoveItem(data);
        }

        // ---------- equipment ----------

        // The equipped weapon and its mods (stack instance data), or {0, 0} when none / unmodded.
        uint32_t ReadEquippedWeaponMods(RE::TESObjectREFR* ref, CoopModEntry* out, uint8_t& count)
        {
            count = 0;
            auto* inv = ref ? ref->inventoryList : nullptr;
            if (!inv) return 0;
            for (auto& item : inv->data) {
                if (!item.object || item.object->GetFormType() != RE::ENUM_FORM_ID::kWEAP) continue;
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get())
                    if (s->IsEquipped()) {
                        count = ReadMods(s->extra.get(), out);
                        return item.object->GetFormID();
                    }
            }
            return 0;
        }

        // Mods as a comparable list (resend / re-equip when they change).
        std::vector<uint32_t> ModKey(uint32_t weapon, const CoopModEntry* mods, uint8_t count)
        {
            std::vector<uint32_t> k{ weapon };
            for (uint8_t i = 0; i < count; ++i) k.push_back(mods[i].modFormId ^ (uint32_t(mods[i].index) << 24));
            return k;
        }

        std::vector<uint32_t> g_lastSentEquip;
        std::vector<uint32_t> g_lastSentMods;
        Clock::time_point g_lastEquipSend{};
        std::unordered_map<uint32_t, std::vector<uint32_t>> g_wantEquip;  // playerId -> forms
        struct WantMods {
            uint32_t weapon = 0;
            uint8_t count = 0;
            CoopModEntry mods[kMaxItemMods]{};
            bool explicitlyEmpty = false;
            bool hasPowerArmor = false;
            uint32_t preArmorTorso = 0; // optional display hint on this snapshot only
            uint32_t displayTorso = 0;   // local substitution, never a part of the sender's inventory
            const char* displaySource = nullptr;
            Clock::time_point receivedAt{};
        };
        constexpr auto kOutfitPeriod = std::chrono::seconds(5);
        constexpr auto kOutfitGrace = std::chrono::milliseconds(1500);
        Clock::time_point g_joinOutfitRetry{};
        uint64_t g_outfitSession = 0;
        struct OutfitHint {
            uint32_t torso = 0;
            Clock::time_point armorUntil{};
            bool seenInRoster = false;
        };
        std::unordered_map<uint32_t, OutfitHint> g_outfitHints;   // by peer, not transient body FormID
        struct BodyVis {
            bool waitingForOutfit = false, pendingClothing = false, no3D = false;
            Clock::time_point no3DSince{}, lastLog{}, lastFadeLog{}, shownAt{}, nextVerify{};
        };
        std::unordered_map<uint32_t, BodyVis> g_bodyVis;
        std::unordered_map<uint32_t, WantMods> g_wantMods;                   // playerId -> weapon mods
        std::unordered_map<uint32_t, std::vector<uint32_t>> g_appliedMods;   // body FormID -> ModKey applied
        // Quick weapon swaps (the guest went 10mm, shotgun, 10mm, laser musket within seconds in a
        // museum fight, and the host's game crashed during the next one). Every change drops a modded copy,
        // picks it up and rebuilds the body's 3D, so a change is only applied once it has held for a moment
        // and at most every kEquipMinGap per body: a run of swaps ends up as one rebuild with the last weapon.
        std::unordered_map<uint32_t, Clock::time_point> g_wantChangedAt;     // playerId -> last change received
        std::unordered_map<uint32_t, Clock::time_point> g_equipAppliedAt;    // body FormID -> last change applied
        constexpr auto kEquipSettle = std::chrono::milliseconds(350);
        constexpr auto kEquipMinGap = std::chrono::milliseconds(900);

        // What we last put on each body (body FormID -> sorted forms). The engine's equipped
        // flags on inventory stacks are not set for NPC bodies (verified in game: always empty),
        // so we track our own changes instead of reading equip state back.
        std::unordered_map<uint32_t, std::vector<uint32_t>> g_appliedEquip;
        struct EquipVerify { Clock::time_point at; int round = 0; bool periodic = false; };
        std::unordered_map<uint32_t, EquipVerify> g_equipVerify;   // body FormID -> check its clothing then
        std::unordered_map<uint32_t, int> g_periodicFixes;          // body FormID -> fixes found by the 10 s check

        constexpr uint32_t kVault111Suit = 0x0001EED7;
        constexpr uint32_t kBodySlot = 1u << (33 - 30);
        uint32_t ClothingSlots(uint32_t id)
        {
            auto* armor = LookupForm<RE::TESObjectARMO>(id);
            return armor && !IsPowerArmorItem(armor) ? armor->bipedModelData.bipedObjectSlots : 0;
        }

        // Only the wearer can tell a late joiner what was actually equipped
        // before the frame hid the ordinary outfit. Never guess from spare gear.
        struct LocalOutfit {
            uint32_t torso = 0;
            Clock::time_point missingSince{};
            bool inArmor = false;
            bool usingFrame = false;
        } g_localOutfit;

        void RememberLocalOutfit(const std::vector<uint32_t>& equipped, bool inArmor, Clock::time_point now)
        {
            auto& last = g_localOutfit;
            if (!inArmor) {
                for (auto id : equipped) {
                    if (id < kDynamicFormIdStart && (ClothingSlots(id) & kBodySlot)) {
                        last = { id, {}, false };
                        return;
                    }
                }
                // The engine can clear worn flags just before entering a frame.
                if (last.missingSince == Clock::time_point{}) last.missingSince = now;
            }
            if (last.missingSince != Clock::time_point{}) {
                // Inserting a core can take over eight seconds. Activity samples
                // actual frame furniture at the end of the tick, so latch that
                // evidence across the last step out of furniture and into PA.
                last.usingFrame |= Activity::UsingLocalFrame();
                const auto limit = last.usingFrame ? std::chrono::seconds(12) : kOutfitPeriod;
                if (now - last.missingSince >= limit) last.torso = 0;
            }
            if (inArmor) {
                last.missingSince = {};
                last.usingFrame = false;
            }
            last.inArmor = inArmor;
        }

        // A peer in power armor may report only the frame, a weapon and accessories.
        // Keep the body slot (33) covered on the ordinary mirror, including a new body
        // in a different cell. Never copy our player's outfit or create a usable frame.
        void ResolvePlayerOutfit(uint32_t pid, std::vector<uint32_t>& forms, WantMods& wm)
        {
            if (wm.displayTorso) std::erase(forms, wm.displayTorso);
            wm.displayTorso = 0;
            wm.displaySource = nullptr;
            auto& hint = g_outfitHints[pid];
            if (wm.explicitlyEmpty) { hint.torso = 0; return; }
            uint32_t occupied = 0;
            for (auto id : forms) {
                const auto slots = ClothingSlots(id);
                if (slots & kBodySlot) {
                    if (id < kDynamicFormIdStart) hint.torso = id;
                    return;
                }
                occupied |= slots;
            }
            if (!wm.hasPowerArmor && Clock::now() >= hint.armorUntil) return;
            // Validate the hint in our load order. Never cache a substitution
            // as real equipment, even when the original outfit was a 111 suit.
            for (auto id : {wm.preArmorTorso, hint.torso, kVault111Suit}) {
                if (!id || id >= kDynamicFormIdStart) continue;
                const auto slots = ClothingSlots(id);
                if (!(slots & kBodySlot) || (slots & occupied)) continue;
                wm.displayTorso = id;
                wm.displaySource = id == wm.preArmorTorso ? "sender" : id == hint.torso ? "cached" : "vault-111";
                forms.insert(std::lower_bound(forms.begin(), forms.end(), id), id);
                break;
            }
        }

        // Equipment and armor status are independent messages and may arrive in either order.
        void ObservePlayerArmor(uint32_t pid, bool inArmor, Clock::time_point received)
        {
            const auto deadline = received + kOutfitPeriod + kOutfitGrace;
            if (Clock::now() >= deadline) return;
            g_outfitHints[pid].armorUntil = inArmor ? deadline : Clock::time_point{};
            auto it = g_wantMods.find(pid);
            if (it == g_wantMods.end() || Clock::now() - it->second.receivedAt > kOutfitPeriod + kOutfitGrace) return;
            const auto old = it->second.displayTorso;
            ResolvePlayerOutfit(pid, g_wantEquip.at(pid), it->second);
            if (old != it->second.displayTorso) g_wantChangedAt[pid] = Clock::now();
        }

        void PruneOutfitHints(const auto& peers)
        {
            for (auto it = g_outfitHints.begin(); it != g_outfitHints.end();) {
                const auto pid = it->first;
                if (peers.contains(pid)) {
                    it->second.seenInRoster = true;
                    ++it;
                    continue;
                }
                // A reliable outfit can precede a new player's first position. Once
                // seen, remove its resolved target too when the peer actually leaves.
                const auto snapshot = g_wantMods.find(pid);
                if (!it->second.seenInRoster && (it->second.armorUntil > Clock::now() ||
                    (snapshot != g_wantMods.end() && Clock::now() - snapshot->second.receivedAt <= kOutfitPeriod + kOutfitGrace))) {
                    ++it;
                    continue;
                }
                g_wantMods.erase(pid);
                g_wantEquip.erase(pid);
                g_wantChangedAt.erase(pid);
                it = g_outfitHints.erase(it);
            }
        }

        void PollLocalEquipment()
        {
            auto* pl = RE::PlayerCharacter::GetSingleton();
            if (!pl || !pl->inventoryList) return;
            auto equipped = CollectEquipped(pl);
            CoopEquipmentMsg msg{};
            msg.weaponFormId = ReadEquippedWeaponMods(pl, msg.weaponMods, msg.numWeaponMods);
            auto mods = ModKey(msg.weaponFormId, msg.weaponMods, msg.numWeaponMods);
            const auto now = Clock::now();
            const bool inArmor = RE::PowerArmor::PlayerInPowerArmor();
            const bool changedArmor = inArmor != g_localOutfit.inArmor;
            // An initial hello also gets one retry, coalesced across simultaneous arrivals.
            const bool retry = g_joinOutfitRetry != Clock::time_point{} && now >= g_joinOutfitRetry;
            if (!retry && !changedArmor && equipped == g_lastSentEquip && mods == g_lastSentMods && now - g_lastEquipSend < kOutfitPeriod) return;
            RememberLocalOutfit(equipped, inArmor, now);
            if (retry) g_joinOutfitRetry = {};
            if (mods != g_lastSentMods)
                REX::INFO("[Coop] our weapon {:08X}: {} mod(s) sent", msg.weaponFormId, msg.numWeaponMods);
            g_lastSentEquip = equipped;
            g_lastSentMods = std::move(mods);
            g_lastEquipSend = now;

            msg.count = static_cast<uint8_t>(std::min<size_t>(equipped.size(), std::size(msg.forms)));
            for (uint8_t i = 0; i < msg.count; ++i) msg.forms[i] = equipped[i];
            if (inArmor) {
                if (changedArmor || retry)
                    REX::INFO("[Body] PA clothing hint sending torso {:08X} (0 = unknown)", g_localOutfit.torso);
                Send(MessageType::CoopEquipment, CoopArmoredEquipmentMsg{ msg, CoopArmoredEquipmentMsg::kTag, g_localOutfit.torso });
            } else {
                Send(MessageType::CoopEquipment, msg);
            }
        }

        // A weapon with its player's mods (pipe pistol, not the base pipe gun's SMG). Same route as
        // dropped items: a world copy gets the mods, then the body picks it up like an NPC would.
        bool GiveModdedWeapon(RE::Actor* body, RE::TESBoundObject* obj, const WantMods& wm)
        {
            AddItems(body, obj, 1);
            RE::TESObjectREFR::RemoveItemData data(obj, 1);
            data.reason = RE::ITEM_REMOVE_REASON::KDropping;
            const RE::NiPoint3 at = body->GetPosition();
            data.dropLoc = &at;
            auto ref = body->RemoveItem(data).get();
            if (!ref) {
                REX::WARN("[Coop] body {:#x}: couldn't place {:08X} to put its mods on", body->GetFormID(), obj->GetFormID());
                AddItems(body, obj, 1);
                return false;
            }
            ApplyMods(ref.get(), wm.mods, wm.count);
            const bool taken = ref->ActivateRef(body, nullptr, 1, false, false, false);
            if (!taken || body->GetInventoryObjectCount(obj) == 0) {
                REX::WARN("[Coop] body {:#x}: picking up modded {:08X} failed; plain one instead", body->GetFormID(), obj->GetFormID());
                ref->Disable();
                ref->SetDelete(true);
                AddItems(body, obj, 1);
                return false;
            }
            return true;
        }

        // The instance data of a body's stack of this object (a modded weapon's), so EquipObject
        // picks that stack: equipping the bare base object found no match and left the hands empty.
        RE::TBO_InstanceData* StackInstance(RE::Actor* body, RE::TESBoundObject* obj, uint32_t& stackId)
        {
            auto* inv = body ? body->inventoryList : nullptr;
            if (!inv) return nullptr;
            for (auto& item : inv->data) {
                if (item.object != obj) continue;
                uint32_t i = 0;
                for (auto* s = item.stackData.get(); s; s = s->nextStack.get(), ++i) {
                    if (!s->extra) continue;
                    auto* d = s->extra->GetByType<RE::ExtraInstanceData>();
                    if (!d || !d->data) {   // not built yet: the game makes it from the stack's mods
                        RE::BGSMod::Template::Items::CreateInstanceDataForObjectAndExtra(*obj, *s->extra, nullptr, false);
                        d = s->extra->GetByType<RE::ExtraInstanceData>();
                    }
                    if (d && d->data) { stackId = i; return d->data.get(); }
                }
            }
            return nullptr;
        }

        // The applied-form cache describes requested changes, not whether clothing is visible yet.
        std::vector<RE::TESBoundObject*> MissingClothing(const std::vector<uint32_t>& wanted, const std::vector<uint32_t>& worn)
        {
            std::vector<RE::TESBoundObject*> missing;
            for (auto fid : wanted) {
                auto* obj = LookupForm<RE::TESBoundObject>(fid);
                if (obj && obj->GetFormType() == RE::ENUM_FORM_ID::kARMO && !IsPowerArmorItem(obj) &&
                    !std::binary_search(worn.begin(), worn.end(), fid)) missing.push_back(obj);
            }
            return missing;
        }

        void ApplyEquipmentToBodies()
        {
            auto* mgr = RE::ActorEquipManager::GetSingleton();
            if (!mgr) return;
            for (auto& [pid, bodyId] : GetBodies()) {
                auto want = g_wantEquip.find(pid);
                if (want == g_wantEquip.end()) continue;
                auto* body = LookupForm<RE::Actor>(bodyId);
                if (!body || body == RE::PlayerCharacter::GetSingleton() || !body->Get3D()) continue;

                const WantMods wm = g_wantMods[pid];
                const auto modKey = ModKey(wm.weapon, wm.mods, wm.count);
                auto applied = g_appliedEquip.find(bodyId);
                const bool modsChanged = g_appliedMods[bodyId] != modKey;

                // A rebuild (clothing off) can leave the body wearing less than it was given: the
                // guest took off a jumpsuit and the body had nothing on at all, then only the jumpsuit when it went
                // back on (players saw that player invisible until a Pip-Boy close rebuilt the body). Checked 1.5 s
                // after a change: missing clothing is put on again, and a body still wrong after that is rebuilt.
                // Update 29: also every 10 s without a change - "naked while clothed" kept being reported, e.g. after a
                // body's 3D was rebuilt by a cell load, where nothing had changed so nothing was checked.
                {
                    auto& next = g_bodyVis[bodyId].nextVerify;
                    if (Clock::now() >= next) {
                        next = Clock::now() + std::chrono::seconds(10);
                        // At most 6 fixes per body from these checks: a game that never reports a body's worn items
                        // must not have its bodies re-dressed every 10 s.
                        if (applied != g_appliedEquip.end() && !g_equipVerify.contains(bodyId) && g_periodicFixes[bodyId] < 6)
                            g_equipVerify[bodyId] = { Clock::now(), 0, true };
                    }
                }
                if (auto v = g_equipVerify.find(bodyId); v != g_equipVerify.end() && Clock::now() >= v->second.at &&
                    applied != g_appliedEquip.end() && applied->second == want->second && !modsChanged) {
                    const auto missing = MissingClothing(applied->second, CollectEquipped(body));
                    auto& visibility = g_bodyVis[bodyId];
                    if (missing.empty()) {
                        visibility.pendingClothing = false;
                        g_equipVerify.erase(v);
                    } else if (v->second.round == 0) {
                        if (v->second.periodic) ++g_periodicFixes[bodyId];
                        for (auto* obj : missing) {
                            if (body->GetInventoryObjectCount(obj) == 0) AddItems(body, obj, 1);
                            RE::BGSObjectInstance inst(obj, nullptr);
                            mgr->EquipObject(body, inst, 0, 1, nullptr, false, true, false, true, false);
                        }
                        REX::WARN("[Coop] body {:#x} (player {}): {} piece(s) of clothing fell off after the change: put on again",
                            bodyId, pid, missing.size());
                        v->second = { Clock::now() + std::chrono::milliseconds(1500), 1 };
                    } else {
                        g_equipVerify.erase(v);
                        // A missing first outfit must not respawn the actor and restart its visibility deadline.
                        if (visibility.waitingForOutfit) continue;
                        // At most once a minute per player: an engine that never reports a body's worn items
                        // (seen in early builds) must not rebuild it over and over.
                        static std::unordered_map<uint32_t, Clock::time_point> s_rebuiltAt;
                        auto& last = s_rebuiltAt[pid];
                        if (last != Clock::time_point{} && Clock::now() - last < std::chrono::seconds(60)) continue;
                        last = Clock::now();
                        Appearance::RequestRespawn(pid);
                        REX::WARN("[Coop] body {:#x} (player {}): still missing {} piece(s) of clothing: body rebuilt", bodyId, pid,
                            missing.size());
                        continue;
                    }
                }
                if (applied != g_appliedEquip.end() && applied->second == want->second && !modsChanged) continue;
                if (applied != g_appliedEquip.end()) {   // the first outfit goes on at once
                    const auto now = Clock::now();
                    if (now - g_wantChangedAt[pid] < kEquipSettle || now - g_equipAppliedAt[bodyId] < kEquipMinGap) continue;
                }
                g_equipAppliedAt[bodyId] = Clock::now();
                const auto& w = want->second;
                auto wanted = [&](uint32_t fid) { return std::binary_search(w.begin(), w.end(), fid); };

                // Swapping a weapon while one is drawn can leave the old model in the hands (bat and
                // pistol at once). Put it away first; the body sync draws again if its player has
                // a weapon out.
                GraphOverride::AllowWeaponSwap(body);
                if (body->GetWeaponMagicDrawn()) body->DrawWeaponMagicHands(false);

                // Clothing taken off with nothing put on in its place: the item left the inventory but
                // the body kept wearing its model until the next change (the host
                // stripped, the guest still saw the jumpsuit). A 3D rebuild shows what's really worn.
                bool armorRemoved = false;
                if (applied == g_appliedEquip.end()) {
                    // Only mirror actors are dressed here. Do not inherit unrelated spawn gear.
                    for (auto& [fid, n] : CollectContents(body)) {
                        auto* obj = LookupForm<RE::TESBoundObject>(fid);
                        if (!obj || wanted(fid)) continue;
                        const auto type = obj->GetFormType();
                        if (type == RE::ENUM_FORM_ID::kWEAP || type == RE::ENUM_FORM_ID::kARMO) RemoveItems(body, obj, n);
                    }
                } else {
                    for (uint32_t fid : applied->second) {
                        if (wanted(fid)) continue;
                        auto* obj = LookupForm<RE::TESBoundObject>(fid);
                        if (!obj) continue;
                        const auto n = static_cast<int32_t>(body->GetInventoryObjectCount(obj));
                        if (n > 0) RemoveItems(body, obj, n);
                        if (obj->GetFormType() == RE::ENUM_FORM_ID::kARMO) armorRemoved = true;
                    }
                }

                std::vector<uint32_t> before = applied == g_appliedEquip.end() ? std::vector<uint32_t>{} : applied->second;
                // Same weapon, other mods: take the old one away so it's given again with the new ones.
                const bool remod = modsChanged && wm.weapon && std::binary_search(w.begin(), w.end(), wm.weapon);
                if (remod && std::binary_search(before.begin(), before.end(), wm.weapon)) {
                    if (auto* old = LookupForm<RE::TESBoundObject>(wm.weapon)) {
                        const auto n = static_cast<int32_t>(body->GetInventoryObjectCount(old));
                        if (n > 0) RemoveItems(body, old, n);
                    }
                    std::erase(before, wm.weapon);
                }
                // Did the weapon change? Then the hand model has to be rebuilt (EquipObject alone
                // leaves the old weapon's 3D in the hand).
                auto weapons = [](const std::vector<uint32_t>& v) {
                    std::vector<uint32_t> out;
                    for (auto f : v)
                        if (auto* o = LookupForm<RE::TESForm>(f); o && o->GetFormType() == RE::ENUM_FORM_ID::kWEAP) out.push_back(f);
                    return out;
                };
                bool weaponChanged = applied != g_appliedEquip.end() && weapons(before) != weapons(w);
                for (uint32_t fid : w) {
                    if (std::binary_search(before.begin(), before.end(), fid)) continue;
                    auto* obj = LookupForm<RE::TESBoundObject>(fid);
                    if (!obj) continue;
                    if (fid == wm.weapon && wm.count > 0) {
                        const auto n = static_cast<int32_t>(body->GetInventoryObjectCount(obj));
                        if (n > 0) RemoveItems(body, obj, n);   // an unmodded copy from before
                        const bool ok = GiveModdedWeapon(body, obj, wm);
                        REX::INFO("[Coop] body {:#x} (player {}): weapon {:08X} with {} mod(s): {}", bodyId, pid, fid, wm.count,
                            ok ? "given" : "fell back to the plain one");
                        weaponChanged = true;   // rebuild the hand model with the mods
                    } else if (body->GetInventoryObjectCount(obj) == 0) {
                        AddItems(body, obj, 1);
                    }
                    uint32_t stackId = 0;
                    RE::TBO_InstanceData* data = (fid == wm.weapon && wm.count > 0) ? StackInstance(body, obj, stackId) : nullptr;
                    RE::BGSObjectInstance inst(obj, data);
                    const bool equipped = mgr->EquipObject(body, inst, stackId, 1, nullptr, false, true, false, true, false);
                    if (fid == wm.weapon && wm.count > 0)
                        REX::INFO("[Coop] body {:#x}: modded {:08X} equip (stack {}, instance {}) -> {}", bodyId, fid, stackId,
                            data != nullptr, equipped);
                }
                if (weaponChanged || armorRemoved) body->Reset3D(false, 0, true, 0);
                const auto worn = CollectEquipped(body);
                auto& visibility = g_bodyVis[bodyId];
                visibility.pendingClothing = visibility.waitingForOutfit && !MissingClothing(w, worn).empty();
                // If the first application failed, use the existing single clothing retry sooner.
                const auto delay = visibility.pendingClothing ? std::chrono::milliseconds(250) : kOutfitGrace;
                g_equipVerify[bodyId] = { Clock::now() + delay, 0 };
                g_appliedEquip[bodyId] = w;
                g_appliedMods[bodyId] = modKey;
                g_stats.applied++;
                if (wm.displayTorso)
                    REX::INFO("[Body] PA outfit player {} actor {:#x} torso {:08X} source {}", pid, bodyId,
                        wm.displayTorso, wm.displaySource);
                REX::INFO("[Coop] body {:#x} (player {}) equipment applied: {} items", bodyId, pid, w.size());
                auto list = [](const std::vector<uint32_t>& v) {
                    std::string out;
                    for (auto f : v) { char b[12]; std::snprintf(b, sizeof(b), " %08X", f); out += b; }
                    return out;
                };
                REX::INFO("[Coop]   wanted:{} | body now has equipped:{}", list(w), list(worn));
            }
        }

        // ---------- combat ----------

        // Client: driven NPC (local FormID) -> its owner and its FormID in the owner's game.
        struct NpcOwner {
            uint32_t ownerId;
            uint32_t formId;
            Clock::time_point at;
            RE::ObjectRefHandle handle{};

            bool Matches(RE::Actor* actor, uint32_t owner, uint32_t source) const
            {
                return ownerId == owner && formId == source && handle.get().get() == actor;
            }
        };
        std::unordered_map<uint32_t, NpcOwner> g_npcOwners;
        // When our side last hit each copy (local FormID): its death here is ours to report (burning, see ApplyNpcHealth).
        std::unordered_map<uint32_t, Clock::time_point> g_ourHitAt;
        std::unordered_map<uint32_t, std::pair<Clock::time_point, int>> g_deathReported;   // local FormID -> last report, count
        // Keeps bodies alive and full: their player's health lives in their own game. The damage
        // itself is forwarded per hit by HitSink (measuring health drops counted physics bumps and,
        // whenever the body's maximum moved, the same "loss" again every tick).
        // A borrowed FaceGen head brings its neck gore cap (shown only after a decapitation on
        // real NPCs); on a body it drew as a red band around the neck. Hide it whenever a body's
        // 3D is (re)built.
        std::unordered_map<uint32_t, RE::NiAVObject*> g_bodyGoreChecked;

        void HideGoreCaps(RE::Actor* body)
        {
            auto* root = body ? body->Get3D() : nullptr;
            if (!root) return;
            auto& seen = g_bodyGoreChecked[body->GetFormID()];
            if (seen == root) return;
            seen = root;
            int hidden = 0;
            std::function<void(RE::NiAVObject*, int)> walk = [&](RE::NiAVObject* o, int depth) {
                if (!o || depth > 40) return;
                const char* nm = o->GetName().c_str();
                if (nm && std::strstr(nm, "Gore") && !o->GetAppCulled()) { o->SetAppCulled(true); ++hidden; }
                if (auto* node = o->IsNode())
                    for (auto& child : node->children) walk(child.get(), depth + 1);
            };
            walk(root, 0);
            if (hidden) REX::INFO("[Coop] body {:#x}: hid {} gore cap(s)", body->GetFormID(), hidden);
        }

        // A body that exists (it can be targeted) but is never drawn: the joiner in the first real
        // test saw only the host's name tag after spawning it right at the end of a fast-travel
        // load. Log each body's render state now and then, undo a stuck fade-in or cull, and
        // replace a body whose 3D never shows up.
        void WatchBodyVisibility(uint32_t pid, RE::Actor* body)
        {
            if (!body) return;
            const auto now = Clock::now();
            auto& v = g_bodyVis[body->GetFormID()];
            // The equipment tick can be first to see freshly loaded 3D.
            if (v.waitingForOutfit) UpdateBodyReveal(pid, body, false);
            auto* root = body->Get3D();
            auto* fade = root ? root->IsFadeNode() : nullptr;
            auto* cell = body->GetParentCell();
            if (now - v.lastLog > std::chrono::seconds(10)) {
                v.lastLog = now;
                REX::INFO("[Body] player {} {:#x}: 3D {} culled {} fade {:.2f} disabled {} cell {:#x} attached {}", pid,
                    body->GetFormID(), root != nullptr, root && root->GetAppCulled(), fade ? fade->currentFade : -1.0f,
                    body->IsDisabled(), cell ? cell->GetFormID() : 0u, cell && cell->IsAttached());
            }
            if (!root) {
                if (!v.no3D) { v.no3D = true; v.no3DSince = now; }
                if (now - v.no3DSince > std::chrono::seconds(6) && cell && cell->IsAttached()) {
                    REX::WARN("[Body] player {}: body {:#x} has had no 3D for 6 s in a loaded cell, replacing it", pid, body->GetFormID());
                    v = {};
                    Appearance::RequestRespawn(pid);
                }
                return;
            }
            v.no3D = false;
            if (v.shownAt == Clock::time_point{}) v.shownAt = now;
            if (v.waitingForOutfit) return;
            if (root->GetAppCulled()) {
                root->SetAppCulled(false);
                REX::WARN("[Body] player {}: body 3D was culled, shown again", pid);
            }
            // A new body's fade-in stalls at ~0.09 every time (its AI is held): it stayed invisible for 4-5 s after
            // each spawn or rebuild. A real fade-in is over in well under a second.
            if (fade && fade->currentFade < 0.5f && now - v.shownAt > std::chrono::milliseconds(1200)) {
                // Some fades come back every frame (seen 10/s after a body rebuild): log the first few.
                if (now - v.lastFadeLog > std::chrono::seconds(5)) {
                    v.lastFadeLog = now;
                    auto* me = RE::PlayerCharacter::GetSingleton();
                    auto* ui = RE::UI::GetSingleton();
                    REX::WARN("[Body] player {}: body stuck faded out ({:.2f}), forced visible | {:.0f} units from us, menu {}, workshop {}", pid,
                        fade->currentFade, me ? body->GetPosition().GetDistance(me->GetPosition()) : -1.0f, ui ? ui->menuMode : 0u,
                        ui && ui->GetMenuOpen("WorkshopMenu"));
                }
                fade->currentFade = 1.0f;
            }
        }

        void WatchBodyDamage()
        {
            auto* hp = HealthAV();
            if (!hp) return;
            for (auto& [pid, bodyId] : GetBodies()) {
                auto* body = LookupForm<RE::Actor>(bodyId);
                if (!body) continue;
                if (body->IsDead(false)) continue;   // main.cpp replaces it with a fresh body
                if (body->GetActorValue(*hp) < 50000.0f)
                    body->ModActorValue(RE::ACTOR_VALUE_MODIFIER::kDamage, *hp, 100000.0f);  // capped at full
            }
        }

        std::atomic<int64_t> g_loadedAtMs{ 0 };   // steady clock, last kPostLoadGame

        void OnPlayerDamage(const CoopPlayerDamageMsg& m)
        {
            auto& net = NetworkClient::GetInstance();
            if (m.targetPlayerId != net.GetPlayerId()) return;
            auto* pl = RE::PlayerCharacter::GetSingleton();
            auto* hp = HealthAV();
            if (!pl || !hp || m.damage <= 0.0f || m.damage > 100000.0f) return;
            // Wasteland Wars: crewmates (and players of the same faction) can't hurt each other.
            if (!m.byNpc && Wars::Mode() && Wars::Teams::Friendly(m.senderId)) {
                static int s_crew = 0;
                if (s_crew++ < 20) REX::INFO("[Coop] player {}'s hit for {:.1f} ignored: same side", m.senderId, m.damage);
                return;
            }
            // Campaign only: in Wars other sides are meant to hurt each other (crews/factions are handled above).
            if (!m.byNpc && !Wars::Mode() && !g_settings.friendlyFire) {
                static int s_ff = 0;
                if (s_ff++ < 20) REX::INFO("[Coop] player {}'s hit for {:.1f} ignored: friendly fire is off", m.senderId, m.damage);
                return;
            }
            // Hits that queued up while we lay dead and the save reloaded landed on the fresh character
            //.
            const int64_t nowMs = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now().time_since_epoch()).count();
            if (pl->IsDead(false) || nowMs - g_loadedAtMs.load() < 3000) {
                static int s_dropped = 0;
                if (s_dropped++ < 20) REX::INFO("[Coop] player {}'s hit for {:.1f} dropped (dead or just loaded)", m.senderId, m.damage);
                return;
            }
            // An NPC we can't see hit us (it isn't in our world, isn't loaded, or its plugin isn't installed):
            // no hits from enemies we can't fight back.
            if (m.byNpc >= kNpcCauseMin) {
                RE::Actor* npc = DynamicActors::ResolveNpc(m.senderId, m.byNpc);
                const bool visible = npc && npc->Get3D() && !npc->IsDisabled() && !npc->IsDead(false) &&
                                     npc->GetPosition().GetDistance(pl->GetPosition()) < 12000.0f;
                if (!visible) {
                    static int s_unseen = 0;
                    if (s_unseen++ < 30)
                        REX::WARN("[Coop] player {}'s NPC {:#x} hit us for {:.1f}, but it isn't here for us ({}): ignored", m.senderId,
                            m.byNpc, m.damage, !npc ? "no such NPC" : !npc->Get3D() ? "not loaded" : npc->IsDisabled() ? "disabled" : npc->IsDead(false) ? "dead here" : "far away");
                    return;
                }
            }
            pl->ModActorValue(RE::ACTOR_VALUE_MODIFIER::kDamage, *hp, -m.damage);
            g_stats.applied++;
            const float left = pl->GetActorValue(*hp);
            if (m.byNpc) REX::INFO("[Coop] an NPC in player {}'s game hit us for {:.1f} ({:.0f} health left)", m.senderId, m.damage, left);
            else REX::INFO("[Coop] player {} hit us for {:.1f} ({:.0f} health left)", m.senderId, m.damage, left);
            // Health alone can sit at 0 without the player dying; the real hit would have killed.
            // Wasteland Wars: no game death - the Wars death (loot bag, respawn) takes it from here.
            if (left <= 0.0f && Wars::Live()) return;
            if (left <= 0.0f && Downed::HoldsDeath()) return;   // campaign: down, not dead (the clamp keeps 1 health)
            if (left <= 0.0f && !pl->IsDead(false)) {
                // Only a real PvP shot names the other player's body as the killer (an NPC's kill credited to
                // the friend's body: 's "killed by player 1").
                RE::Actor* attacker = nullptr;
                if (!m.byNpc)
                    for (auto& [pid, bodyId] : GetBodies())
                        if (pid == m.senderId) attacker = LookupForm<RE::Actor>(bodyId);
                pl->KillImpl(attacker, m.damage, true, false);
                REX::INFO("[Coop] killed by {} {}", m.byNpc ? "an NPC in player" : "player", m.senderId);
            }
        }

        bool IsEssential(RE::Actor* a)
        {
            if (!a) return false;
            if (a->boolFlags.any(RE::Actor::BOOL_FLAGS::kEssential)) return true;
            auto* npc = a->GetNPC();
            return npc && npc->IsEssential();
        }

        void OnNpcDamage(const CoopNpcDamageMsg& m)
        {
            if (m.ownerId != Authority::MyId()) return;   // the NPC's owner applies hits
            auto* npc = LookupForm<RE::Actor>(m.npcFormId);
            auto* hp = HealthAV();
            if (!npc || !hp || npc->IsDead(false) || m.damage <= 0.0f || m.damage > 100000.0f) return;
            // Our companion: another player's shot is friendly fire, and a forwarded hit never kills it (KillImpl
            // would get past "essential" and kill Piper for good); the game's own hits still knock it down.
            if (DynamicActors::IsOurCompanion(npc)) {
                if (!g_settings.friendlyFire) return;
                const float room = npc->GetActorValue(*hp) - 1.0f;
                if (room > 0.0f) npc->ModActorValue(RE::ACTOR_VALUE_MODIFIER::kDamage, *hp, -std::min(m.damage, room));
                REX::INFO("[Coop] player {} hit our companion {:#x} for {:.1f}", m.senderId, m.npcFormId, m.damage);
                return;
            }
            // An essential NPC (Preston, Codsworth, quest people) goes down, never dies, the same as from our own
            // hits: a forwarded killing blow through KillImpl would get past "essential" and end its quests.
            if (IsEssential(npc)) {
                const float room = npc->GetActorValue(*hp) - 1.0f;
                if (room > 0.0f) npc->ModActorValue(RE::ACTOR_VALUE_MODIFIER::kDamage, *hp, -std::min(m.damage, room));
                g_stats.applied++;
                REX::INFO("[Coop] player {} hit our essential NPC {:#x} for {:.1f} (stops at 1 health)", m.senderId, m.npcFormId, m.damage);
                return;
            }
            npc->ModActorValue(RE::ACTOR_VALUE_MODIFIER::kDamage, *hp, -m.damage);
            if (npc->GetActorValue(*hp) <= 0.0f && !npc->IsDead(false)) {
                // Credit the attacking player's body so aggro/kill credit points at someone real.
                RE::Actor* attacker = nullptr;
                for (auto& [pid, bodyId] : GetBodies())
                    if (pid == m.senderId) attacker = LookupForm<RE::Actor>(bodyId);
                npc->KillImpl(attacker, m.damage, true, false);
            }
            g_stats.applied++;
            REX::INFO("[Coop] player {} hit our NPC {:#x} for {:.1f}", m.senderId, m.npcFormId, m.damage);
        }

        // ---------- NPC equipment ----------
        // What an NPC wears and holds as its own game shows it. Armor from the biped (the models really
        // on it; skin and race parts aren't in its inventory), the weapon from its equipped items, that
        // weapon's mods from its inventory stack or, drawn, from the model in its hands.
        struct Worn
        {
            std::vector<uint32_t> forms;   // sorted: armor + weapon
            uint32_t weapon = 0;
            uint8_t numMods = 0;
            CoopModEntry mods[kMaxItemMods]{};
            Clock::time_point receivedAt{};  // only for a remote snapshot, never on the wire
            CompanionPA companionPA = CompanionPA::unknown;
        };

        bool IsWeapon(const RE::TESForm* f) { return f && f->GetFormType() == RE::ENUM_FORM_ID::kWEAP; }

        Worn ReadWorn(RE::Actor* a)
        {
            Worn w;
            if (!a) return w;
            auto* biped = a->biped.get();
            if (biped) {
                for (std::size_t i = 0; i < std::to_underlying(RE::BIPED_OBJECT::kEditorTotal); ++i) {
                    auto* obj = biped->object[i].parent.object;
                    auto* bound = obj && obj->GetFormType() == RE::ENUM_FORM_ID::kARMO ? obj->As<RE::TESBoundObject>() : nullptr;
                    if (bound && a->GetInventoryObjectCount(bound) > 0) w.forms.push_back(bound->GetFormID());
                }
            }
            auto* mh = a->currentProcess ? a->currentProcess->middleHigh : nullptr;
            if (mh) {
                RE::BSAutoLock l{ mh->equippedItemsLock };
                for (auto& e : mh->equippedItems)
                    if (IsWeapon(e.item.object)) { w.weapon = e.item.object->GetFormID(); break; }
            }
            if (w.weapon) {
                w.forms.push_back(w.weapon);
                // Mods: the equipped stack, else the drawn model's, else the only modded stack it carries.
                const RE::BGSObjectInstanceExtra* drawnMods = nullptr;
                if (biped)
                    for (std::size_t i = std::to_underlying(RE::BIPED_OBJECT::kEditorTotal); i < std::to_underlying(RE::BIPED_OBJECT::kTotal); ++i)
                        if (auto& b = biped->object[i]; b.parent.object && b.parent.object->GetFormID() == w.weapon && b.modExtra) { drawnMods = b.modExtra; break; }
                uint8_t anyMods = 0;
                CoopModEntry any[kMaxItemMods]{};
                if (auto* inv = a->inventoryList)
                    for (auto& item : inv->data) {
                        if (!item.object || item.object->GetFormID() != w.weapon) continue;
                        for (auto* st = item.stackData.get(); st && !w.numMods; st = st->nextStack.get()) {
                            if (st->IsEquipped()) w.numMods = ReadMods(st->extra.get(), w.mods);
                            else if (!anyMods) anyMods = ReadMods(st->extra.get(), any);
                        }
                    }
                if (!w.numMods && drawnMods) w.numMods = ReadInstanceMods(drawnMods, w.mods);
                if (!w.numMods && anyMods) { w.numMods = anyMods; std::copy_n(any, anyMods, w.mods); }
            }
            std::sort(w.forms.begin(), w.forms.end());
            w.forms.erase(std::unique(w.forms.begin(), w.forms.end()), w.forms.end());
            return w;
        }

        Worn ReadOwnedNpcWorn(RE::Actor* a)
        {
            Worn w = ReadWorn(a);
            if (!a || !DynamicActors::IsOurCompanion(a)) return w;
            w.companionPA = RE::PowerArmor::ActorInPowerArmor(*a) ? CompanionPA::inFrame : CompanionPA::onFoot;
            if (w.companionPA != CompanionPA::inFrame) return w;

            // A frame can hide the actual pieces from the biped. Keep its visible
            // PA items and supplement them only from equipped stacks. Never send
            // partial underclothes as an outfit, even to peers ignoring the PA flag.
            std::erase_if(w.forms, [&](uint32_t id) {
                return id != w.weapon && (!id || id >= kDynamicFormIdStart || !IsPowerArmorItem(LookupForm<RE::TESBoundObject>(id)));
            });
            if (auto* inv = a->inventoryList) {
                for (auto& item : inv->data) {
                    auto* obj = item.object;
                    if (!obj || !obj->GetFormID() || obj->GetFormID() >= kDynamicFormIdStart || !IsPowerArmorItem(obj)) continue;
                    for (auto* st = item.stackData.get(); st; st = st->nextStack.get()) {
                        if (st->count > 0 && st->IsEquipped()) {
                            w.forms.push_back(obj->GetFormID());
                            break;
                        }
                    }
                }
                std::sort(w.forms.begin(), w.forms.end());
                w.forms.erase(std::unique(w.forms.begin(), w.forms.end()), w.forms.end());
            }
            return w;
        }

        std::vector<uint32_t> WornKey(const Worn& w)
        {
            auto k = ModKey(w.weapon, w.mods, w.numMods);
            k.push_back(static_cast<uint32_t>(w.companionPA));
            k.insert(k.end(), w.forms.begin(), w.forms.end());
            return k;
        }

        struct SentWorn { std::vector<uint32_t> key; Clock::time_point at; RE::ObjectRefHandle handle{}; };
        std::unordered_map<uint32_t, SentWorn> g_npcWornSent;                   // owner: our FormID -> last sent
        std::unordered_map<uint64_t, Worn> g_npcWornWant;                       // mirror: (owner, owner FormID) -> latest
        struct OutfitCheck {
            std::vector<uint32_t> weaponKey;
            CompanionPA companionPA = CompanionPA::unknown;
            std::vector<uint32_t> requestedArmor;  // latest list, even while the frame prevents dressing
            std::vector<uint32_t> attemptedArmor;  // last actionable list, independent of weapon changes
            Clock::time_point due{};
            unsigned repairs = 0;
            bool pending = false;
        };
        std::unordered_map<uint32_t, OutfitCheck> g_npcWornApplied;
        std::unordered_map<uint32_t, Clock::time_point> g_npcRedrawAt;          // mirror: weapon swapped, draw it again after

        Clock::time_point g_referencesSince{};

        void ResetReferenceCaches()
        {
            // A packet already queued during loading belongs to the old set of references.
            g_referencesSince = Clock::now();
            g_npcWornSent.clear();
            g_npcWornWant.clear();
            g_npcWornApplied.clear();
            g_npcRedrawAt.clear();
        }

        uint64_t NpcEquipmentKey(uint32_t owner, uint32_t source)
        {
            return (static_cast<uint64_t>(owner) << 32) | source;
        }

        void ForgetNpcEquipment(uint32_t local)
        {
            // Read the old source before the hit route is removed or rebound.
            if (auto it = g_npcOwners.find(local); it != g_npcOwners.end())
                g_npcWornWant.erase(NpcEquipmentKey(it->second.ownerId, it->second.formId));
            g_npcWornSent.erase(local);
            g_npcWornApplied.erase(local);
            g_npcRedrawAt.erase(local);
        }

        void TrackNpcOwner(RE::Actor* actor, uint32_t owner, uint32_t source)
        {
            const uint32_t local = actor->GetFormID();
            auto it = g_npcOwners.find(local);
            if (it != g_npcOwners.end() && it->second.Matches(actor, owner, source)) {
                it->second.at = Clock::now();
                return;
            }
            ForgetNpcEquipment(local);
            g_npcOwners[local] = { owner, source, Clock::now(), actor->GetHandle() };
        }

        std::string ArmorList(const Worn& w)
        {
            std::string list;
            for (uint32_t fid : w.forms)
                if (fid != w.weapon) list += std::format(" {:08X}", fid);
            return list.empty() ? " none" : list;
        }

        std::string DescribeCompanionPA(const Worn& w)
        {
            constexpr uint32_t kIsPowerArmorFrame = 0x0015503F;
            unsigned frames = 0, otherPA = 0;
            for (uint32_t id : w.forms) {
                if (id == w.weapon) continue;
                auto* armo = LookupForm<RE::TESObjectARMO>(id);
                if (!armo) continue;
                if (static_cast<RE::BGSKeywordForm*>(armo)->HasKeywordID(kIsPowerArmorFrame)) ++frames;
                else if (IsPowerArmorItem(armo)) ++otherPA;
            }
            const char* state = w.companionPA == CompanionPA::inFrame ? "in-frame" :
                w.companionPA == CompanionPA::onFoot ? "on-foot" : "unknown";
            return std::format("{} frames={} otherPA={}", state, frames, otherPA);
        }

        // Owner side, once a second: every NPC our game runs, sent when it changes and every 10 s (late
        // joiners, freshly spawned copies).
        void SendNpcEquipment()
        {
            static Clock::time_point s_next{};
            const auto now = Clock::now();
            if (now < s_next) return;
            s_next = now + std::chrono::seconds(1);
            auto* pl = RE::PlayerCharacter::GetSingleton();
            auto* tes = RE::TES::GetSingleton();
            if (!pl || !tes) return;
            std::vector<RE::Actor*> mine;
            tes->ForEachReferenceInRange(pl->GetPosition(), Range::Loaded(), [&](RE::TESObjectREFR* ref) {
                auto* a = ref ? ref->As<RE::Actor>() : nullptr;
                const uint32_t fid = a ? a->GetFormID() : 0;
                // Body bases are built at runtime (>= FFF00000): a body just spawned isn't registered yet.
                auto* base = a ? a->GetObjectReference() : nullptr;
                if (base && base->GetFormID() >= 0xFFF00000) return RE::BSContainer::ForEachResult::kContinue;
                if (a && a != pl && !a->IsDisabled() && !a->IsDeleted() && !a->IsDead(false) && a->Get3D() && !GetPlayerIdForBody(fid) &&
                    !(fid >= kDynamicFormIdStart && DynamicActors::IsMirrorCopy(fid)) && Authority::IOwn(a))
                    mine.push_back(a);
                return RE::BSContainer::ForEachResult::kContinue;
            });
            int sent = 0;
            for (auto* a : mine) {
                if (sent >= 16) break;
                const Worn w = ReadOwnedNpcWorn(a);
                auto key = WornKey(w);
                auto& last = g_npcWornSent[a->GetFormID()];
                const bool unchanged = last.handle.get().get() == a && last.key == key;
                if (unchanged && now - last.at < std::chrono::seconds(10)) continue;
                if (!unchanged)
                    REX::INFO("[NpcGear] our NPC {:#x}: weapon {:08X} ({} mods), {} items sent", a->GetFormID(), w.weapon, w.numMods, w.forms.size());
                if (!unchanged && w.companionPA != CompanionPA::unknown)
                    REX::INFO("[NpcGear] companion {:#x} worn armor:{} sourcePA {}", a->GetFormID(), ArmorList(w), DescribeCompanionPA(w));
                last = { std::move(key), now, a->GetHandle() };
                CoopNpcEquipmentMsg msg{};
                msg.npcFormId = a->GetFormID();
                msg.companionPA = w.companionPA;
                msg.count = static_cast<uint8_t>(std::min<size_t>(w.forms.size(), std::size(msg.forms)));
                for (uint8_t i = 0; i < msg.count; ++i) msg.forms[i] = w.forms[i];
                msg.weaponFormId = w.weapon;
                msg.numWeaponMods = w.numMods;
                std::copy_n(w.mods, w.numMods, msg.weaponMods);
                Send(MessageType::CoopNpcEquipment, msg);
                ++sent;
            }
        }

        void OnNpcEquipment(const CoopNpcEquipmentMsg& m, Clock::time_point receivedAt)
        {
            Worn w;
            w.receivedAt = receivedAt;
            if (m.companionPA == CompanionPA::inFrame || m.companionPA == CompanionPA::onFoot)
                w.companionPA = m.companionPA;
            const uint8_t n = std::min<uint8_t>(m.count, static_cast<uint8_t>(std::size(m.forms)));
            w.forms.assign(m.forms, m.forms + n);
            std::sort(w.forms.begin(), w.forms.end());
            w.forms.erase(std::unique(w.forms.begin(), w.forms.end()), w.forms.end());
            w.weapon = m.weaponFormId;
            w.numMods = std::min<uint8_t>(m.numWeaponMods, static_cast<uint8_t>(kMaxItemMods));
            std::copy_n(m.weaponMods, w.numMods, w.mods);
            g_npcWornWant[NpcEquipmentKey(m.senderId, m.npcFormId)] = std::move(w);
        }

        // Only a complete ordinary outfit can authorize removing clothing. A power armor
        // snapshot does not describe the underlying outfit of a companion without its frame.
        struct ArmorChanges {
            std::vector<RE::TESBoundObject*> off, on;
            bool protectedOutfit = false;
        };

        ArmorChanges CompareNpcArmor(const Worn& want, const Worn& cur)
        {
            if (want.companionPA == CompanionPA::inFrame) return { {}, {}, true };
            ArmorChanges changes;
            bool hasArmor = false;
            for (uint32_t f : want.forms) {
                if (f == want.weapon) continue;
                auto* obj = LookupForm<RE::TESBoundObject>(f);
                if (!obj || obj->GetFormType() != RE::ENUM_FORM_ID::kARMO || IsPowerArmorItem(obj))
                    return { {}, {}, true };
                hasArmor = true;
                if (!std::binary_search(cur.forms.begin(), cur.forms.end(), f)) changes.on.push_back(obj);
            }
            if (!hasArmor) return changes;  // no biped yet on the sender
            for (uint32_t f : cur.forms) {
                if (f == cur.weapon) continue;
                auto* obj = LookupForm<RE::TESBoundObject>(f);
                if (IsPowerArmorItem(obj)) return { {}, {}, true };
                if (obj && obj->GetFormType() == RE::ENUM_FORM_ID::kARMO &&
                    !std::binary_search(want.forms.begin(), want.forms.end(), f)) changes.off.push_back(obj);
            }
            return changes;
        }

        void ApplyNpcArmor(RE::Actor* a, RE::ActorEquipManager* mgr, OutfitCheck& check, const ArmorChanges& delta,
            const Worn& want, const Worn& cur, Clock::time_point now, int& off, int& on)
        {
            // A skipped list never consumes the first attempt. Do not let a weapon
            // change or a temporary PA snapshot reopen the budget for this outfit.
            const bool first = check.requestedArmor != check.attemptedArmor;
            if (first) {
                check.repairs = 0;
                check.pending = false;
            }
            if (delta.off.empty() && delta.on.empty()) {
                if (check.pending)
                    REX::INFO("[NpcGear] mirror {:#x} armor verified:{}", a->GetFormID(), ArmorList(cur));
                check.pending = false;
            } else {
                if (!first && check.repairs >= 2) {
                    check.due = Clock::time_point::max();
                    REX::WARN("[NpcGear] mirror {:#x} armor still differs after retries, wanted:{} worn:{}",
                        a->GetFormID(), ArmorList(want), ArmorList(cur));
                    return;
                }
                if (!first) ++check.repairs;
                check.pending = true;
                check.due = now + std::chrono::milliseconds(1500);
                for (auto* obj : delta.on) {
                    if (a->GetInventoryObjectCount(obj) == 0) {
                        // A missing item already offered to this actor may have been traded away.
                        if (std::binary_search(check.attemptedArmor.begin(), check.attemptedArmor.end(), obj->GetFormID())) continue;
                        AddItems(a, obj, 1);
                    }
                    RE::BGSObjectInstance inst(obj, nullptr);
                    if (mgr->EquipObject(a, inst, 0, 1, nullptr, false, true, false, true, false)) ++on;
                }
                // Keep the old clothes until a later read actually sees the replacements.
                if (delta.on.empty()) {
                    for (auto* obj : delta.off) {
                        RE::BGSObjectInstance inst(obj, nullptr);
                        if (mgr->UnequipObject(a, &inst, 1, nullptr, 0, false, true, false, true, nullptr)) ++off;
                    }
                }
            }
            if (first) check.attemptedArmor = check.requestedArmor;
        }

        // Mirror side: dress and arm our copy as its owner's is (a few NPCs per tick: equipping rebuilds models).
        void ApplyNpcEquipment()
        {
            auto* mgr = RE::ActorEquipManager::GetSingleton();
            if (!mgr) return;
            int done = 0;
            const auto now = Clock::now();
            for (auto& [key, want] : g_npcWornWant) {
                if (done >= 3) break;
                const uint32_t owner = static_cast<uint32_t>(key >> 32), fid = static_cast<uint32_t>(key);
                auto* a = DynamicActors::ResolveNpc(owner, fid);
                // Gear is normally refreshed every 10 s. A live position alone must not
                // let an old outfit overwrite edits long after the last equipment message.
                if (want.receivedAt > now || now - want.receivedAt > std::chrono::seconds(15)) continue;
                if (!a || a->IsDisabled() || a->IsDeleted() || !a->Get3D() || a->IsDead(false) || Authority::IOwn(a)) continue;
                const uint32_t local = a->GetFormID();
                auto o = g_npcOwners.find(local);   // only while mirrored (driven by NpcsSync)
                if (o == g_npcOwners.end() || !o->second.Matches(a, owner, fid) || now - o->second.at > std::chrono::seconds(2)) continue;
                auto weaponKey = ModKey(want.weapon, want.mods, want.numMods);
                auto armor = want.forms;
                std::erase(armor, want.weapon);
                auto& check = g_npcWornApplied[local];
                const bool newWeapon = check.weaponKey != weaponKey;
                const bool newArmor = check.requestedArmor != armor || check.companionPA != want.companionPA;
                const bool verifyArmor = newArmor || now >= check.due;
                if (!newWeapon && !verifyArmor) continue;
                ++done;
                const Worn cur = ReadWorn(a);
                int off = 0, on = 0;
                if (verifyArmor) {
                    if (newArmor) {
                        check.requestedArmor = std::move(armor);
                        check.companionPA = want.companionPA;
                    }
                    const auto delta = CompareNpcArmor(want, cur);
                    const bool inFrame = RE::PowerArmor::ActorInPowerArmor(*a);
                    const bool protect = inFrame || delta.protectedOutfit || check.requestedArmor.empty();
                    if (newArmor && (protect || DynamicActors::IsCompanionKey(owner, fid)))
                        REX::INFO("[NpcGear] mirror {:#x} wanted armor:{} worn:{} preserve outfit {} owner {}:{:#x} sourcePA {} localPA {}",
                            local, ArmorList(want), ArmorList(cur), protect, owner, fid, DescribeCompanionPA(want), inFrame);
                    check.due = now + (inFrame ? std::chrono::milliseconds(1500) : std::chrono::seconds(10));
                    if (!protect) ApplyNpcArmor(a, mgr, check, delta, want, cur, now, off, on);
                }
                if (!newWeapon && !newArmor && !on && !off) continue;
                const bool newBase = check.weaponKey.empty() || check.weaponKey.front() != want.weapon;
                if (newWeapon) check.weaponKey = std::move(weaponKey);
                bool weaponChanged = false;
                if (newWeapon && want.weapon && cur.weapon != want.weapon) {
                    auto* obj = LookupForm<RE::TESBoundObject>(want.weapon);
                    if (obj && obj->GetFormType() == RE::ENUM_FORM_ID::kWEAP && (newBase || a->GetInventoryObjectCount(obj) > 0)) {
                        uint32_t stackId = 0;
                        RE::TBO_InstanceData* data = nullptr;
                        // An existing stack can be the player's own customized gun.
                        // Reuse it and leave all other stacks intact.
                        if (want.numMods && a->GetInventoryObjectCount(obj) == 0) {
                            WantMods wm;
                            wm.weapon = want.weapon;
                            wm.count = want.numMods;
                            std::copy_n(want.mods, want.numMods, wm.mods);
                            GiveModdedWeapon(a, obj, wm);
                        } else if (a->GetInventoryObjectCount(obj) == 0) {
                            AddItems(a, obj, 1);
                        }
                        if (want.numMods) data = StackInstance(a, obj, stackId);
                        // Rounds for it (its caliber after mods): an NPC holding a gun it has no ammo for
                        // never drew it, so the copy stood empty-handed while its owner's fired.
                        auto* weap = obj->As<RE::TESObjectWEAP>();
                        RE::TESAmmo* ammo = data ? static_cast<RE::TESObjectWEAP::InstanceData*>(data)->ammo : nullptr;
                        if (!ammo && weap) ammo = weap->weaponData.ammo;
                        if (newBase && ammo && a->GetInventoryObjectCount(ammo) < 20) AddItems(a, ammo, 40);
                        RE::BGSObjectInstance inst(obj, data);
                        weaponChanged = mgr->EquipObject(a, inst, stackId, 1, nullptr, false, true, false, true, false);
                    }
                }
                if (weaponChanged || on || off) a->Reset3D(false, 0, true, 0);
                if (weaponChanged) g_npcRedrawAt[local] = now + std::chrono::milliseconds(800);
                REX::INFO("[NpcGear] mirror {:#x} (player {}'s {:#x}): weapon {:08X} -> {:08X} ({} mods{}), armor {} off {} on", local, owner,
                    fid, cur.weapon, want.weapon, want.numMods, weaponChanged ? ", equipped" : "", off, on);
            }
        }

        // ---------- items ----------

        // An opening reply can describe the instant BEFORE a transfer. Never apply
        // that reply after a change. Static boxes can request a separate post-debit list.
        struct PendingContainer {
            Clock::time_point sent;
            RE::ObjectRefHandle handle;
            uint32_t owner, ref, responder;
            std::deque<uint32_t> replies;
            std::unordered_map<uint32_t, int32_t> contents;
            bool afterPickup = false;
        };
        constexpr auto kContainerWait = std::chrono::seconds(5);
        std::unordered_map<uint32_t, PendingContainer> g_pendingSnapshot;

        bool IsLootTarget(RE::TESObjectREFR* ref)
        {
            auto* base = ref->GetObjectReference();
            if (base && base->GetFormType() == RE::ENUM_FORM_ID::kCONT) return true;
            auto* actor = ref->As<RE::Actor>();
            return actor && static_cast<RE::ACTOR_LIFE_STATE>(actor->lifeState) == RE::ACTOR_LIFE_STATE::kDead;
        }

        uint32_t ContainerAuthority(RE::TESObjectREFR* cont)
        {
            if (Authority::IOwn(cont)) return Authority::MyId();
            uint32_t owner = 0, ref = 0;
            if (DynamicActors::OwnerOf(cont->GetFormID(), owner, ref)) return owner;
            return Authority::OwnerOf(Authority::SpaceOf(cont), cont->GetPosition());
        }

        bool IsStaticBox(RE::TESObjectREFR* cont, uint32_t owner, uint32_t ref)
        {
            if (owner || !ref || ref >= kDynamicFormIdStart || !cont || cont->GetFormID() != ref) return false;
            auto* base = cont->GetObjectReference();
            return base && base->GetFormType() == RE::ENUM_FORM_ID::kCONT;
        }

        uint32_t NextContainerRequest()
        {
            static uint32_t next = 0;   // keep counting across saves and reconnects
            if (++next == 0) ++next;
            return next;
        }

        void RequestContainer(RE::TESObjectREFR* cont, uint32_t owner, uint32_t ref)
        {
            const auto now = Clock::now();
            std::erase_if(g_pendingSnapshot, [now](const auto& pair) {
                return now - pair.second.sent >= kContainerWait || !pair.second.handle.get();
            });
            const uint32_t local = cont->GetFormID();
            // Quick loot may activate the same box for every stack. Don't let a
            // second open bypass an outstanding debit, even if the host paused.
            if (auto it = g_pendingSnapshot.find(local); it != g_pendingSnapshot.end()) {
                const auto& p = it->second;
                if (p.afterPickup && p.owner == owner && p.ref == ref && p.responder == Authority::HostId() &&
                    p.handle.get().get() == cont) return;
            }
            const auto responder = ContainerAuthority(cont);
            if (!responder || responder == Authority::MyId()) {
                g_pendingSnapshot.erase(local);
                return;
            }
            // A second activation supersedes an unanswered opening request.
            const auto next = NextContainerRequest();
            g_pendingSnapshot[local] = { now, cont->GetHandle(), owner, ref, responder, {next}, CollectContents(cont) };
            CoopContainerSnapshotReqMsg msg{};
            msg.containerFormId = ref;
            msg.ownerId = owner;
            msg.requestId = next;
            Send(MessageType::CoopContainerSnapshotReq, msg);
        }

        void SendContainerChange(uint32_t local, const CoopContainerChangeMsg& msg)
        {
            auto previous = g_pendingSnapshot.extract(local);
            REX::INFO("[Loot] local {:#x} source {}:{:#x} item {:08X} delta {} cancelled snapshot {}",
                local, msg.ownerId, msg.containerFormId, msg.itemFormId, msg.count, !previous.empty());
            // Quick loot can take from a different local roll before the opening reply.
            // Bind a fresh request to the removal itself, never to an independent timer:
            // a host that missed the change must not refill the box from its old list.
            if (!previous.empty() && msg.count < 0 && !msg.ownerId && local == msg.containerFormId) {
                auto& p = previous.mapped();
                auto held = p.handle.get();
                auto* cont = held.get();
                const auto now = Clock::now();
                if (!p.owner && p.ref == local && now - p.sent < kContainerWait &&
                    p.responder == Authority::HostId() && p.responder != Authority::MyId() &&
                    IsStaticBox(cont, 0, local) && !cont->IsDeleted() && !cont->IsDisabled() &&
                    cont->Get3D() && cont->inventoryList && ContainerAuthority(cont) == p.responder) {
                    // The engine can change several stacks before delivering their
                    // events. Never treat an unexplained change as a safe baseline.
                    auto it = p.contents.find(msg.itemFormId);
                    if (it != p.contents.end() && msg.count >= -it->second) {
                        it->second += msg.count;
                        if (!it->second) p.contents.erase(it);
                        if (p.contents == CollectContents(cont)) {
                            if (!p.afterPickup) {
                                p.replies.clear();  // invalidate the pre-transfer snapshot
                                p.afterPickup = true;
                                p.sent = now;
                            }
                            const auto next = NextContainerRequest();
                            p.replies.push_back(next);
                            REX::INFO("[Loot] box {:#x} pickup request {} to host {}", local, next, p.responder);
                            g_pendingSnapshot.insert(std::move(previous));
                            Send(MessageType::CoopContainerChange, CoopContainerPickupMsg{ msg, next });
                            return;
                        }
                    }
                    REX::INFO("[Loot] box {:#x} inventory changed before pickup event, delta only", local);
                }
            }
            Send(MessageType::CoopContainerChange, msg);
        }

        void OnSnapshotRequest(const CoopContainerSnapshotReqMsg& m, uint32_t checkedItem = 0, int32_t left = 0);

        void OnContainerChange(const CoopContainerChangeMsg& m, uint32_t pickupRequest = 0)
        {
            auto* cont = ResolveRef(m.ownerId, m.containerFormId);
            auto* obj = LookupForm<RE::TESBoundObject>(m.itemFormId);
            if (!cont || !obj || m.count == 0) {
                if (pickupRequest)
                    REX::INFO("[Loot] box {:#x} pickup {} unresolved, no reply", m.containerFormId, pickupRequest);
                return;
            }
            if (Activity::LocalPlayerUsingFrame(cont)) {
                REX::INFO("[FrameGuard] busy {:08X} skipped player {} item {:08X} delta {}",
                    cont->GetFormID(), m.senderId, m.itemFormId, m.count);
                return;
            }
            g_pendingSnapshot.erase(cont->GetFormID());   // another player changed it while we waited
            if (m.count > 0 && m.numMods > 0) {
                int32_t added = 0;
                for (int32_t i = 0; i < std::min(m.count, 20); ++i)
                    if (AddModdedItem(cont, obj, m.mods, m.numMods)) ++added;
                if (added < m.count) AddItems(cont, obj, m.count - added);
                CoopModEntry back[kMaxItemMods]{};
                uint8_t seen = 0;
                if (auto* inv = cont->inventoryList)
                    for (auto& it : inv->data)
                        if (it.object == obj)
                            for (auto* st = it.stackData.get(); st && !seen; st = st->nextStack.get()) seen = ReadMods(st->extra.get(), back);
                REX::INFO("[Coop] player {} put {:08X} x{} with {} mod(s) into {:#x}: {} modded, stack reads {} mod(s)", m.senderId,
                    m.itemFormId, m.count, m.numMods, cont->GetFormID(), added, seen);
            } else if (m.count > 0) {
                AddItems(cont, obj, m.count);
            } else {
                const int32_t have = static_cast<int32_t>(cont->GetInventoryObjectCount(obj));
                const int32_t take = std::min(have, -m.count);
                if (take > 0) RemoveItems(cont, obj, take);
                if (IsStaticBox(cont, m.ownerId, m.containerFormId) && Authority::MyId() == Authority::HostId()) {
                    const auto left = static_cast<int32_t>(cont->GetInventoryObjectCount(obj));
                    const bool confirmed = take == -m.count && left == have - take;
                    REX::INFO("[Loot] box {:#x} player {} item {:08X} delta {} before {} after {} confirmed {} request {}",
                        m.containerFormId, m.senderId, m.itemFormId, m.count, have, left, confirmed, pickupRequest);
                    if (pickupRequest && confirmed)
                        OnSnapshotRequest({ m.senderId, m.containerFormId, 0, pickupRequest }, m.itemFormId, left);
                }
            }
            g_stats.containerOps++;
            g_stats.applied++;
        }

        void ReceiveContainerChange(const CoopInboxItem& item)
        {
            if (auto* pickup = As<CoopContainerPickupMsg>(item); pickup && item.payload.size() == sizeof(*pickup))
                OnContainerChange(pickup->change, pickup->requestId);
            else if (auto* change = As<CoopContainerChangeMsg>(item))
                OnContainerChange(*change);
        }

        void OnWorldRefTaken(const CoopWorldRefTakenMsg& m)
        {
            auto* ref = LookupForm<RE::TESObjectREFR>(m.refFormId);
            if (!ref || ref->IsDisabled()) return;
            if (Activity::IsPowerArmorFrame(ref)) {
                REX::INFO("[FrameGuard] ignored world pickup {:08X} from player {}", m.refFormId, m.senderId);
                return;
            }
            // The host's world is the real one: an item taken there is gone. A guest only hides it while
            // connected (its own save gets it back), like the host's scrapped objects.
            if (IsHost()) ref->Disable();
            else Workshop::HideRef(ref);
            g_stats.applied++;
        }

        void OnSnapshotRequest(const CoopContainerSnapshotReqMsg& m, uint32_t checkedItem, int32_t left)
        {
            if (!m.senderId || !m.requestId) return;
            auto* cont = ResolveRef(m.ownerId, m.containerFormId);
            // An uninitialized inventory is not an empty inventory. A remote NPC
            // can also be alive here even if the requester saw a corpse.
            if (!cont || !cont->Get3D() || cont->IsDeleted() || cont->IsDisabled() ||
                !cont->inventoryList || !IsLootTarget(cont) || !Authority::IOwn(cont)) return;
            CoopContainerSnapshotMsg out{};
            out.containerFormId = m.containerFormId;
            out.ownerId = m.ownerId;
            out.requesterId = m.senderId;
            out.requestId = m.requestId;
            const auto contents = CollectContents(cont);
            if (checkedItem) {
                const auto it = contents.find(checkedItem);
                if ((it == contents.end() ? 0 : it->second) != left) return;
            }
            for (auto& [fid, n] : contents) {
                if (out.count >= std::size(out.entries)) return;  // a partial list would delete the rest
                out.entries[out.count++] = { fid, n };
            }
            Send(MessageType::CoopContainerSnapshot, out);
        }

        void OnSnapshot(const CoopContainerSnapshotMsg& m)
        {
            if (m.requesterId != Authority::MyId() || !m.requestId || m.count > std::size(m.entries)) return;
            auto* cont = ResolveRef(m.ownerId, m.containerFormId);
            if (!cont) return;
            auto it = g_pendingSnapshot.find(cont->GetFormID());
            if (it == g_pendingSnapshot.end() || it->second.replies.front() != m.requestId ||
                it->second.responder != m.senderId || it->second.owner != m.ownerId ||
                it->second.ref != m.containerFormId) return;
            // Reliable ordered delivery. A later success must never mask an earlier
            // failed removal in the same burst. Only apply the last confirmed list.
            if (it->second.replies.size() > 1) {
                it->second.replies.pop_front();
                return;
            }
            auto pending = std::move(it->second);
            g_pendingSnapshot.erase(it);  // consume before the engine can call back into the container sink
            if (pending.afterPickup && (m.senderId != Authority::HostId() ||
                !IsStaticBox(cont, m.ownerId, m.containerFormId))) return;
            if (Clock::now() - pending.sent >= kContainerWait || pending.handle.get().get() != cont ||
                cont->IsDeleted() || cont->IsDisabled() || !cont->Get3D() || !cont->inventoryList ||
                !IsLootTarget(cont) || Authority::IOwn(cont) ||
                ContainerAuthority(cont) != m.senderId) return;
            std::unordered_map<uint32_t, int32_t> want;
            for (uint16_t i = 0; i < m.count; ++i) {
                const auto [fid, count] = m.entries[i];
                if (count <= 0 || count > 1000000 || !LookupForm<RE::TESBoundObject>(fid) ||
                    !want.emplace(fid, count).second) return;
            }

            const auto have = CollectContents(cont);
            if (have != pending.contents) return;  // the inventory may change before its event is delivered
            for (auto& [fid, cnt] : have) {
                auto* obj = LookupForm<RE::TESBoundObject>(fid);
                const auto w = want.find(fid);
                const int32_t target = w == want.end() ? 0 : w->second;
                if (obj && cnt > target) RemoveItems(cont, obj, cnt - target);
            }
            for (auto& [fid, cnt] : want) {
                auto* obj = LookupForm<RE::TESBoundObject>(fid);
                const auto h = have.find(fid);
                const int32_t cur = h == have.end() ? 0 : h->second;
                if (obj && cnt > cur) AddItems(cont, obj, cnt - cur);
            }
            g_stats.containerOps++;
            g_stats.applied++;
            REX::INFO("[Loot] container {:#x} reply {} from player {} ({} stacks)",
                m.containerFormId, m.requestId, m.senderId, m.count);
        }

        // ---------- load-order fingerprint ----------

        bool g_helloSent = false;
        bool g_hostMismatch = false;                  // client: my plugin list differs from the host's
        std::unordered_set<uint32_t> g_badSenders;    // host: clients whose plugin list differs

        struct Fingerprint { uint32_t hash = 0; uint16_t full = 0; uint16_t light = 0; };

        const Fingerprint& MyFingerprint()
        {
            static Fingerprint fp;
            static bool done = false;
            if (done) return fp;
            auto* dh = RE::TESDataHandler::GetSingleton();
            if (!dh) return fp;
            done = true;
            uint32_t h = 2166136261u;
            auto mix = [&](std::string_view name) {
                for (char c : name) { h ^= static_cast<uint8_t>(std::tolower(static_cast<unsigned char>(c))); h *= 16777619u; }
                h ^= '|'; h *= 16777619u;
            };
            std::string list;
            for (auto* f : dh->compiledFileCollection.files) {
                if (!f) continue;
                mix(f->GetFilename()); fp.full++;
                list += std::format("\n  [{:02X}] {}", f->GetCompileIndex(), f->GetFilename());
            }
            h ^= '#'; h *= 16777619u;
            for (auto* f : dh->compiledFileCollection.smallFiles) {
                if (!f) continue;
                mix(f->GetFilename()); fp.light++;
                list += std::format("\n  [FE {:03X}] {}", f->GetSmallFileCompileIndex(), f->GetFilename());
            }
            fp.hash = h;
            REX::INFO("[Coop] load order {:08X} ({} plugins, {} light):{}", fp.hash, fp.full, fp.light, list);
            return fp;
        }

        void SendHello(bool reply)
        {
            const auto& fp = MyFingerprint();
            CoopHelloMsg msg{};
            msg.loadOrderHash = fp.hash;
            msg.fullCount = fp.full;
            msg.lightCount = fp.light;
            msg.isHost = IsHost() ? 1 : 0;
            msg.isReply = reply ? 1 : 0;
            msg.loadedRadius = Range::Loaded();
            Send(MessageType::CoopHello, msg);
        }

        // Our plugin names by load-order slot: lets every other game translate our FormIDs (sync/LoadOrder).
        void SendPluginList()
        {
            const auto list = LoadOrder::BuildMyList(IsHost());
            std::vector<uint8_t> payload(4, 0);   // senderId, stamped by the server
            payload.insert(payload.end(), list.begin(), list.end());
            NetworkClient::GetInstance().SendPacket(MessageType::CoopPluginList, payload.data(), static_cast<uint32_t>(payload.size()));
            g_stats.sent++;
        }

        void OnPluginList(uint32_t sender, const std::vector<uint8_t>& payload)
        {
            if (payload.size() <= 4 || sender == Authority::MyId()) return;
            const bool fresh = !LoadOrder::Known(sender);
            LoadOrder::OnList(sender, payload.data() + 4, payload.size() - 4);
            if (!LoadOrder::Known(sender)) return;
            // Their FormIDs are translated from now on: nothing has to be paused any more.
            g_badSenders.erase(sender);
            if (sender == Authority::HostId()) g_hostMismatch = false;
            const auto diff = LoadOrder::Differences(sender);
            if (fresh && !diff.empty()) {
                std::string who = Appearance::NameOf(sender);
                if (who.empty()) who = std::format("Player {}", sender);
                const std::string text = std::format("Coop Relay: {}'s mods differ from yours. {}Things from those mods won't show for both of you.", who, diff);
                REX::WARN("[LoadOrder] notice: {}", text);
                RE::SendHUDMessage::ShowHUDMessage(text.c_str(), nullptr, false, false);
            }
        }

        void RefreshQuestContext();

        void OnHello(const CoopHelloMsg& m)
        {
            const auto& fp = MyFingerprint();
            // A known plugin list beats the fingerprint: different lists are translated, not paused.
            const bool same = m.loadOrderHash == fp.hash || LoadOrder::Known(m.senderId);
            // A newcomer: tell them our plugins (everyone answers, so guests learn each other's lists too).
            if (!m.isReply && m.senderId != Authority::MyId()) {
                SendPluginList();
                // Use the existing equipment message. Older peers still publish every five seconds.
                if (g_settings.equipment && g_joinOutfitRetry == Clock::time_point{}) {
                    g_lastSentMods.clear();  // ModKey always includes at least the weapon ID
                    g_joinOutfitRetry = Clock::now() + kOutfitGrace;
                }
            }
            Authority::SetRemoteRadius(m.senderId, m.loadedRadius);
            if (m.isHost) {
                Authority::SetHost(m.senderId);
                RefreshQuestContext();
            }
            if (IsHost()) {
                if (same) {
                    g_badSenders.erase(m.senderId);
                } else {
                    g_badSenders.insert(m.senderId);
                    REX::WARN("[Coop] player {} has a DIFFERENT load order ({:08X}, {}+{} plugins; host {:08X}, {}+{}): "
                              "their item/quest/combat sync waits for their plugin list (then it is translated)", m.senderId, m.loadOrderHash, m.fullCount,
                              m.lightCount, fp.hash, fp.full, fp.light);
                }
                if (!m.isReply) SendHello(true);  // tell the newcomer what the host runs
            } else if (m.isHost) {
                g_hostMismatch = !same;
                if (same)
                    REX::INFO("[Coop] load order matches the host ({:08X})", fp.hash);
                else
                    REX::WARN("[Coop] load order DIFFERS from the host ({:08X}, {}+{} plugins; mine {:08X}, {}+{}): "
                              "item/quest/NPC sync waits for its plugin list (then it is translated)", m.loadOrderHash, m.fullCount, m.lightCount, fp.hash, fp.full, fp.light);
            }
        }

        // FormID-based messages are unsafe across different plugin lists.
        bool FormIdSyncAllowed(uint32_t senderId)
        {
            if (LoadOrder::Known(senderId)) return true;   // their FormIDs are translated
            if (g_hostMismatch) return false;
            return !(IsHost() && g_badSenders.contains(senderId));
        }

        // ---------- quests ----------

        std::deque<CoopQuestStageMsg> g_questBacklog;          // ordered live stages and join catch-up
        std::deque<std::pair<uint32_t, uint16_t>> g_snapshotOut;
        // Applied stages are checked a moment later (the console runs the command on its own time).
        struct QuestCheck { uint32_t quest; uint16_t stage; Clock::time_point at; };
        std::vector<QuestCheck> g_pendingQuestCheck;
        std::unordered_map<uint32_t, uint16_t> g_questStages;  // questFormId -> last seen stage
        bool g_questBaseline = false;
        bool g_snapshotRequested = false;
        Clock::time_point g_lastQuestPoll{};

        // Every stage the game sets (quest scripts, dialogue, the console), in the order it sets them. The 2/s poll
        // saw only the last of several stages set at once (10 -> 20 -> 30 in one go): the others' fragments (items,
        // objectives, NPCs moved) never ran in the other games. SetStage runs on Papyrus threads too: queued here.
        std::mutex g_stageLock;
        std::vector<std::pair<uint32_t, uint16_t>> g_stagesSet;
        // Stages done in this game this session (set by the game or applied from the network), by quest: never
        // applied again (a stage set twice runs its fragment twice) and never echoed back.
        std::unordered_map<uint32_t, std::unordered_set<uint16_t>> g_stagesDone;
        // Stages we're applying from the network: their own SetStage (the console fallback goes through the
        // hook) isn't this game's progress, not sent back.
        std::unordered_map<uint32_t, std::unordered_set<uint16_t>> g_stagesApplying;

        struct QuestContext {
            uint64_t session = 0;
            uint32_t host = 0;
            bool enabled = false;
            unsigned relaySkips = 0, otherSkips = 0;
            Clock::time_point joined{}, lastTick{}, resumeAfter{}, requestedAt{}, lastReply{};
            const char* hold = nullptr;
        };
        QuestContext g_questRun;

        void ResetQuestSync()
        {
            g_questRun = {};
            g_questBacklog.clear();
            g_snapshotOut.clear();
            g_pendingQuestCheck.clear();
            g_questStages.clear();
            g_stagesDone.clear();
            g_stagesApplying.clear();
            g_questBaseline = g_snapshotRequested = false;
            g_lastQuestPoll = {};
            std::lock_guard lock(g_stageLock);
            g_stagesSet.clear();
        }

        void RefreshQuestContext()
        {
            const auto session = NetworkClient::GetInstance().ActiveSession();
            const auto host = Authority::HostId();
            if (session != g_questRun.session || host != g_questRun.host || g_settings.quests != g_questRun.enabled) {
                ResetQuestSync();
                g_questRun.session = session;
                g_questRun.host = host;
                g_questRun.enabled = g_settings.quests;
                g_questRun.joined = Clock::now();
            }
            if (!g_settings.questCatchUp && g_snapshotRequested) {
                std::erase_if(g_questBacklog, [](const auto& m) { return m.isSnapshot != 0; });
                g_snapshotRequested = false;
                g_questRun.lastReply = {};
            }
        }

        using SetStageFn = bool (*)(RE::TESQuest*, std::uint16_t);
        REL::Relocation<SetStageFn> g_setStage{ RE::ID::TESQuest::SetStage };

        bool SetStageHook(RE::TESQuest* a_quest, std::uint16_t a_stage)
        {
            const bool ok = g_setStage(a_quest, a_stage);
            if (ok && a_quest) {
                std::lock_guard l(g_stageLock);
                if (g_stagesSet.size() < 4096) g_stagesSet.emplace_back(a_quest->GetFormID(), a_stage);
            }
            return ok;
        }

        // The game's own record of a quest's stages:
        // each stage object has its number at +0x18 (uint16) and "done" in bit 0 of +0x1A. Checked once against the
        // current stage of a few quests (it must read as done) before anything relies on it.
        int g_stageLayout = -1;   // -1 unchecked, 0 doesn't match (old behaviour: current stage only), 1 ok

        bool ReadStage(const RE::TESQuestStage* a_st, uint16_t& a_index, bool& a_done)
        {
            if (!a_st) return false;
            const auto* b = reinterpret_cast<const std::uint8_t*>(a_st);
            std::memcpy(&a_index, b + 0x18, sizeof(a_index));
            a_done = (b[0x1A] & 1) != 0;
            return true;
        }

        bool StageLayoutOk()
        {
            if (g_stageLayout >= 0) return g_stageLayout == 1;
            auto* dh = RE::TESDataHandler::GetSingleton();
            if (!dh) return false;
            int checked = 0, good = 0;
            for (auto* q : dh->GetFormArray<RE::TESQuest>()) {
                if (!q || q->currentStage == 0 || q->stages.empty()) continue;
                bool found = false;
                for (auto* st : q->stages) {
                    uint16_t idx = 0;
                    bool done = false;
                    if (ReadStage(st, idx, done) && idx == q->currentStage) { found = true; if (done) ++good; break; }
                }
                if (found && ++checked >= 20) break;
            }
            g_stageLayout = checked >= 5 && good * 10 >= checked * 9 ? 1 : (checked >= 5 ? 0 : -1);
            if (g_stageLayout >= 0)
                REX::INFO("[Coop] quest stage records: {} ({} of {} current stages read as done)", g_stageLayout ? "readable, earlier stages are caught up too"
                    : "not readable on this game version, only current stages are caught up", good, checked);
            return g_stageLayout == 1;
        }

        // Done in the game's own record.
        bool GameStageDone(uint32_t a_quest, uint16_t a_stage)
        {
            if (!StageLayoutOk()) return false;
            auto* q = LookupForm<RE::TESQuest>(a_quest);
            if (!q) return false;
            for (auto* st : q->stages) {
                uint16_t idx = 0;
                bool done = false;
                if (ReadStage(st, idx, done) && idx == a_stage) return done;
            }
            return false;
        }

        // Done in this game: set by us, or by the game itself.
        bool StageDone(uint32_t a_quest, uint16_t a_stage)
        {
            auto it = g_stagesDone.find(a_quest);
            if (it != g_stagesDone.end() && it->second.count(a_stage)) return true;
            return GameStageDone(a_quest, a_stage);
        }

        // Every stage this game has done for a quest, lowest first (the order quests normally run in).
        std::vector<uint16_t> DoneStages(RE::TESQuest* q)
        {
            std::vector<uint16_t> out;
            if (!q || !StageLayoutOk()) return out;
            for (auto* st : q->stages) {
                uint16_t idx = 0;
                bool done = false;
                if (ReadStage(st, idx, done) && done && idx > 0) out.push_back(idx);
            }
            std::sort(out.begin(), out.end());
            out.erase(std::unique(out.begin(), out.end()), out.end());
            return out;
        }

        bool IsTrackedQuest(RE::TESQuest* q)
        {
            if (!q) return false;
            const char* name = q->GetFullName();
            if (!name || !*name) return false;  // player-facing quests only; radiant/system quests stay local
            // Random encounters (REObjectCT05, RECampKMK01...) belong to the place they fired in: a guest's
            // game can't start them and must not spawn them twice.
            static const char* kEncounters[] = { "REObject", "RECamp", "REScene", "REAssault", "RETravel", "REChokepoint" };
            const char* edid = q->formEditorID.c_str();
            if (edid) {
                // RobCo Battlezone stage 11 damages a sentry bot on entering the arena. Replaying
                // it elsewhere can run limb effects in an unloaded cell. Keep the parent local too:
                // its completion fragment advances the arena quest past the local entry trigger.
                if (_stricmp(edid, "DLC04GZBattlezone") == 0 || _stricmp(edid, "DLC04GZMainQuest") == 0)
                    return false;
                for (const char* p : kEncounters)
                    if (_strnicmp(edid, p, std::strlen(p)) == 0) return false;
            }
            return true;
        }

        // Quest fragments run on the machine that calls SetStage. Replaying another player's
        // recruitment can dismiss our own companion and hand that actor to ordinary NPC sync.
        // Use the local editor ID after load-order translation. Never filter a stage number
        // globally: even companion quests have unrelated objectives and dialogue stages.
        bool IsLocalCompanionStage(const char* editorID, uint16_t stage)
        {
            if (!editorID || !*editorID) return false;
            struct Rule { const char* id; std::initializer_list<uint16_t> stages; };
            static const Rule rules[] = {
                // Recruitment, dismissal and permanent departure. Curie 85 and Ada 70
                // run stage 80 themselves, so filtering just the final packet is too late.
                { "COMCait", { 80, 90, 120, 160 } },
                { "COMCodsworth", { 80, 90, 120, 160 } },
                { "COMCurie", { 50, 80, 85, 90, 120, 160 } },
                { "COMDanse", { 80, 90, 91, 120, 160 } },
                { "COMDeacon", { 70, 80, 90, 91, 120 } },
                { "COMHancock", { 80, 90, 120, 160 } },
                { "COMMacCready", { 80, 90, 120, 160 } },
                { "COMNick", { 80, 90, 120, 160 } },
                { "COMPiper", { 80, 90, 120, 160 } },
                { "COMPreston", { 80, 90, 120, 160 } },
                { "COMStrong", { 80, 90, 120, 160 } },
                { "ComX688", { 80, 90, 91, 120, 160 } },
                { "DogmeatQuest", { 4, 80, 90, 200 } },
                { "Followers", { 10, 20, 30, 40, 50, 60, 70, 80, 1000 } },
                { "DLC01COMRobotCompanion", { 70, 80, 90 } },
                { "DLC01COMRobotCompanionBleep", { 80, 90 } },
                { "DLC01COMRobotCompanionOther", { 80, 90 } },
                { "DLC03_COMOldLongfellow", { 80, 90, 91, 120, 160 } },
                { "DLC04COMGage", { 80, 90, 91, 120, 160 } },
                // Dialogue fragments can also dismiss an actor, directly or via stage 90.
                { "COMCurieTalk", { 10 } },
                { "COMDeaconTalk", { 10 } },
                { "COMHancockTalk", { 10 } },
                { "COMNickTalk", { 10 } },
                { "COMPiperTalk", { 10 } },
                { "COMPrestonTalk", { 10 } },
                { "COMX688Talk", { 10 } },
                { "DLC03_COMOldLongfellowTalk", { 10 } },
                { "DLC04COMGageTalk", { 10 } },
                // These specific story fragments also call the follower manager or
                // forward to a recruitment/dismissal stage. Leave that step to local play.
                { "COMCurieQuest", { 600 } },
                { "COMMacCreadyQuest", { 30, 40, 50 } },
                { "BoS201", { 160 } },
                { "MQ105", { 520 } },
                { "MS07", { 0 } },
                { "MS07c", { 0, 1, 190 } },
                { "MS07cPostQuest", { 10, 20 } },
                { "RR101", { 2 } },
                { "RR303", { 900 } },
                { "RRKickOut", { 100 } },
                { "DLC01MQ04", { 0, 1, 2, 3 } },
                { "DLC01MQ05", { 0, 1 } },
                { "DLC03DialogueFarHarbor", { 9000 } },
                { "DLC04MQ04", { 70 } },
            };
            for (const auto& rule : rules) {
                if (_stricmp(editorID, rule.id) != 0) continue;
                return std::find(rule.stages.begin(), rule.stages.end(), stage) != rule.stages.end();
            }
            return false;
        }

        // The Molecular Level: 500 creates the input layer, 1000 starts a delayed white
        // fade, and 1050 clears it. Replaying them in one batch can clear the screen first.
        // Keep the intervening stages local too: advancing past 500 can skip entry, 1200
        // needs that layer, and 2000 destroys the local relay and disables both doors.
        // Faction fragments 1400/1500 call MQ206 500/1000 even without a direct packet.
        bool IsLocalRelayStage(const char* id, uint16_t stage)
        {
            if (!id || !*id) return false;
            switch (stage) {
            case 500: case 600: case 700: case 1000: case 1050: case 1200: case 2000:
                return _stricmp(id, "MQ206") == 0;
            case 1400: case 1500:
                return _stricmp(id, "MQ206BoS") == 0 || _stricmp(id, "MQ206Min") == 0 || _stricmp(id, "MQ206RR") == 0;
            case 1450:
                return _stricmp(id, "MQ206Min") == 0;
            case 1475:
                return _stricmp(id, "MQ206Min") == 0 || _stricmp(id, "MQ206RR") == 0;
            default:
                return false;
            }
        }

        // These vanilla fragments run a cutscene on the local player. Some hide the screen
        // and then call Utility.Wait (which cannot finish under a modal menu) before moving
        // the player and releasing input. Leave the actual interaction to each player's game.
        bool IsLocalTransitionStage(const char* id, uint16_t stage)
        {
            if (!id || !*id) return false;
            if (IsLocalRelayStage(id, stage)) return true;
            if (_stricmp(id, "DLC03MQ06_WindFarmHandling") == 0) return stage == 5;
            if (_stricmp(id, "DLC03MQ05") == 0 || _stricmp(id, "DLC03MQ06a") == 0) return stage == 200;
            if (_stricmp(id, "MS07b") == 0) return stage == 35 || stage == 37;
            // Launch countdown forces a save; detonation can kill/fade the local player.
            if (_stricmp(id, "DLC03MQ06_NukeHandling") == 0) return stage == 100 || stage == 150;
            return false;
        }

        bool IsLocalQuestStage(const char* id, uint16_t stage)
        {
            return IsLocalCompanionStage(id, stage) || IsLocalTransitionStage(id, stage);
        }

        bool SendQuestStage(uint32_t fid, uint16_t stage, bool request, bool snapshot)
        {
            auto* q = LookupForm<RE::TESQuest>(fid);
            if (!IsTrackedQuest(q) || IsLocalQuestStage(q->formEditorID.c_str(), stage)) return false;
            CoopQuestStageMsg msg{};
            msg.questFormId = fid;
            msg.stage = stage;
            msg.isRequest = request ? 1 : 0;
            msg.isSnapshot = snapshot ? 1 : 0;
            Send(MessageType::CoopQuestStage, msg);
            return true;
        }

        // A guest's own quest progress goes to the host when the guest plays the host's story (caught up on
        // joining, the default) or opted in. Before, a guest who picked up the quest item or killed the target
        // moved the quest in their own game only.
        bool SendsQuestProgress(bool a_host);

        void PollQuests()
        {
            auto* dh = RE::TESDataHandler::GetSingleton();
            if (!dh) return;
            const bool host = IsHost();
            uint32_t tracked = 0;
            for (auto* q : dh->GetFormArray<RE::TESQuest>()) {
                if (!IsTrackedQuest(q)) continue;
                tracked++;
                const uint32_t fid = q->GetFormID();
                const uint16_t stage = q->currentStage;
                auto it = g_questStages.find(fid);
                if (it == g_questStages.end()) {
                    g_questStages[fid] = stage;  // first sight: baseline only
                    continue;
                }
                if (it->second == stage) continue;
                // A stage we applied from the network, still settling (the console's setstage runs later): not ours.
                if (std::any_of(g_pendingQuestCheck.begin(), g_pendingQuestCheck.end(), [&](const auto& c) { return c.quest == fid; })) continue;
                it->second = stage;
                // An unloaded quest can reset to zero. Peers only apply forward progress.
                if (!stage) continue;
                if (g_questBaseline && SendsQuestProgress(host)) {
                    // Host announces; a client asks the host to make it official (opt-in: in own-save
                    // co-op a joiner's quests are their own world's, e.g. a new game's intro stages).
                    if (SendQuestStage(fid, stage, !host, false))
                        REX::INFO("[Coop] quest {:#x} -> stage {} ({})", fid, stage, host ? "broadcast" : "request");
                }
            }
            g_stats.trackedQuests = tracked;

            g_questBaseline = true;
        }

        bool SendsQuestProgress(bool a_host)
        {
            if (a_host || g_settings.shareMyQuests) return true;
            // The queue now holds live updates too. Only pending catch-up should
            // suppress the guest's own progress as it did before.
            return g_settings.questCatchUp && g_snapshotRequested &&
                std::none_of(g_questBacklog.begin(), g_questBacklog.end(), [](const auto& m) { return m.isSnapshot != 0; });
        }

        void DrainStagesSet()
        {
            std::vector<std::pair<uint32_t, uint16_t>> set;
            {
                std::lock_guard l(g_stageLock);
                set.swap(g_stagesSet);
            }
            const bool host = IsHost();
            for (auto [fid, stage] : set) {
                g_stagesDone[fid].insert(stage);
                if (auto it = g_stagesApplying.find(fid); it != g_stagesApplying.end() && it->second.erase(stage)) continue;
                auto* q = LookupForm<RE::TESQuest>(fid);
                if (!IsTrackedQuest(q)) continue;
                g_questStages[fid] = q->currentStage;   // the poll doesn't send it again
                if (!g_questBaseline || !SendsQuestProgress(host)) continue;
                if (SendQuestStage(fid, stage, !host, false))
                    REX::INFO("[Coop] quest {:#x} ({}) stage {} set here: {}", fid, q->formEditorID.c_str(), stage, host ? "broadcast" : "request");
            }
        }

        // Applied stages are checked a moment later (the console runs the command on its own time).

        void CheckAppliedQuests()
        {
            const auto now = Clock::now();
            for (auto it = g_pendingQuestCheck.begin(); it != g_pendingQuestCheck.end();) {
                if (now - it->at < std::chrono::seconds(2)) { ++it; continue; }
                if (auto* q = LookupForm<RE::TESQuest>(it->quest)) {
                    g_questStages[it->quest] = q->currentStage;   // what the console left: no echo
                    // An earlier stage of a catch-up is done, not current: the game's record says whether it ran.
                    const bool took = q->currentStage == it->stage || GameStageDone(it->quest, it->stage);
                    REX::INFO("[Coop] quest {:#x}: now at stage {} (wanted {}){}", it->quest, q->currentStage, it->stage, took ? "" : " - NOT applied");
                }
                it = g_pendingQuestCheck.erase(it);
            }
        }

        bool ApplyQuestStage(const CoopQuestStageMsg& m);
        void OnQuestStage(const CoopQuestStageMsg& m, Clock::time_point receivedAt)
        {
            // The relay broadcasts every snapshot, even when a different guest requested it.
            if (m.isRequest) {
                if (!IsHost() || m.isSnapshot) return;
            } else if (IsHost() || !m.senderId || m.senderId != g_questRun.host) return;
            if (m.isSnapshot) {
                if (!g_settings.questCatchUp || !g_snapshotRequested || receivedAt < g_questRun.requestedAt) return;
                // No end marker on the existing wire. A gap in *receive* time ends the response,
                // regardless of how long the main thread took to process its inbox.
                if (g_questRun.lastReply == Clock::time_point{}) {
                    // An empty or lost reply must not accept a different player's
                    // broadcast for the rest of the session.
                    if (receivedAt - g_questRun.requestedAt > std::chrono::seconds(30)) return;
                } else if (receivedAt - g_questRun.lastReply > std::chrono::seconds(10)) return;
                g_questRun.lastReply = receivedAt;
            }
            if (g_questBacklog.size() < 32768) g_questBacklog.push_back(m);
        }

        const char* QuestBlockReason()
        {
            auto* ui = RE::UI::GetSingleton();
            if (!ui) return "no UI";
            for (const char* name : { "LoadingMenu", "MessageBoxMenu", "FaderMenu", "LevelUpMenu",
                                      "MainMenu", "PauseMenu", "PipboyMenu", "Console" })
                if (ui->GetMenuOpen(name)) return name;
            if (ui->menuMode > 0 || WorldPause::LocalPaused()) return "menu pause";
            if (QuestTravelPending()) return "travel";
            if (!g_questRun.host || !Authority::HostAreaKnown()) return "waiting for host";
            return nullptr;
        }

        bool QuestReplayReady()
        {
            if (!g_questRun.enabled || !g_questRun.session ||
                g_questRun.session != NetworkClient::GetInstance().ActiveSession() ||
                g_questRun.host != Authority::HostId()) return false;
            const auto now = Clock::now();
            if (const auto* reason = QuestBlockReason()) {
                if (!g_questRun.hold || std::strcmp(g_questRun.hold, reason) != 0)
                    REX::INFO("[QuestSync] paused: {} ({} queued)", reason, g_questBacklog.size());
                g_questRun.hold = reason;
                g_questRun.resumeAfter = now + std::chrono::seconds(2);
                return false;
            }
            if (now < g_questRun.resumeAfter) return false;
            if (g_questRun.hold) {
                REX::INFO("[QuestSync] resumed after {} ({} queued)", g_questRun.hold, g_questBacklog.size());
                g_questRun.hold = nullptr;
            }
            return true;
        }

        void DrainQuestBacklog()
        {
            const auto now = Clock::now();
            // A loading screen can suspend the tick itself. Do not spend the settling
            // interval inside that stall, even if the body tick hasn't noticed it yet.
            if (now - g_questRun.lastTick > std::chrono::seconds(1))
                g_questRun.resumeAfter = now + std::chrono::seconds(2);
            g_questRun.lastTick = now;
            const bool ask = !IsHost() && g_questBaseline && !g_snapshotRequested &&
                g_settings.questCatchUp && now - g_questRun.joined > std::chrono::seconds(10);
            if (!ask && g_questBacklog.empty() && !g_questRun.hold) return;
            if (!QuestReplayReady()) return;
            if (ask) {
                g_snapshotRequested = true;
                g_questRun.requestedAt = now;
                Send(MessageType::CoopQuestSnapshotReq, CoopQuestSnapshotReqMsg{});
                REX::INFO("[Coop] asked the host for its quest progress");
            }
            // Up to 4 stages really set per tick; the ones already done or behind cost nothing and don't count.
            int applied = 0, looked = 0;
            while (applied < 4 && looked < 256 && !g_questBacklog.empty()) {
                const auto m = g_questBacklog.front();
                g_questBacklog.pop_front();
                ++looked;
                if (!ApplyQuestStage(m)) continue;
                ++applied;
                if (!QuestReplayReady()) break;
            }
        }

        bool ApplyQuestStage(const CoopQuestStageMsg& m)
        {
            auto* q = LookupForm<RE::TESQuest>(m.questFormId);
            if (!q) return false;
            if (!IsTrackedQuest(q)) {   // e.g. a random encounter from an older host
                // A snapshot from an older host may exhaust the normal log limit before the arena.
                static unsigned skipped = 0, milestones = 0;
                if (skipped++ < 20 || ((m.stage == 11 || m.stage == 1000) && milestones++ < 16))
                    REX::INFO("[Coop] quest {:#x} ({}) stage {} from player {} not synced: local only",
                        m.questFormId, q->formEditorID.c_str(), m.stage, m.senderId);
                return false;
            }
            const bool host = IsHost();
            if (m.isRequest && !host) return false;   // only the host acts on requests
            if (!m.isRequest && host) return false;   // the host is the source of truth
            // Older peers can send these in both live updates and join snapshots.
            // Reject before native SetStage, console fallback, or marking the stage done.
            const char* id = q->formEditorID.c_str();
            const char* source = m.isRequest ? "request" : (m.isSnapshot ? "snapshot" : "live");
            if (IsLocalQuestStage(id, m.stage)) {
                auto& skipped = IsLocalRelayStage(id, m.stage) ? g_questRun.relaySkips : g_questRun.otherSkips;
                if (skipped++ < 30)
                    REX::INFO("[QuestSync] local stage {} {} ignored from player {} ({})", id, m.stage, m.senderId, source);
                return false;
            }
            if (q->currentStage == m.stage) return false;
            // Done here already (this game set it, or its own fragments did after an earlier stage we applied):
            // setting it again re-runs its fragment. Behind this game's progress: not rewound either.
            if (StageDone(m.questFormId, m.stage) || m.stage < q->currentStage) {
                static int s_skipped = 0;
                if (s_skipped++ < 40)
                    REX::INFO("[Coop] quest {:#x} stage {} from player {}: already {} here (at {})", m.questFormId, m.stage, m.senderId,
                        StageDone(m.questFormId, m.stage) ? "done" : "past", q->currentStage);
                return false;
            }

            const uint16_t before = q->currentStage;
            // Papyrus opens the perk message asynchronously. Yield this batch before
            // the next fragment, even if the UI hasn't entered menu mode yet.
            if (id && ((_stricmp(id, "DLC03MQ05") == 0 && m.stage == 1000) ||
                       (_stricmp(id, "DLC03MQ06") == 0 && (m.stage == 255 || m.stage == 530)))) {
                g_questRun.resumeAfter = Clock::now() + std::chrono::seconds(2);
                REX::INFO("[QuestSync] waiting for perk message: {} {}", id, m.stage);
            }
            bool ok = q->SetStage(m.stage);
            const char* how = "SetStage";
            if (!ok) {
                // The native call refused every stage on guests, e.g. for
                // a quest their own story never started. The console's setstage starts it if needed.
                char cmd[48];
                std::snprintf(cmd, sizeof(cmd), "setstage %X %u", m.questFormId, static_cast<unsigned>(m.stage));
                RE::Console::ExecuteCommand(cmd);
                how = "console setstage";
            }
            g_questStages[m.questFormId] = q->currentStage;  // don't echo what we just applied (checked again in 2 s)
            g_stagesDone[m.questFormId].insert(m.stage);
            if (!ok) g_stagesApplying[m.questFormId].insert(m.stage);
            // A guest's progress, now the host's: everyone else gets it too (the guest who asked has it: done there).
            if (host && m.isRequest) SendQuestStage(m.questFormId, m.stage, false, false);
            g_pendingQuestCheck.push_back({ m.questFormId, m.stage, Clock::now() });
            g_stats.questStagesApplied++;
            g_stats.applied++;
            REX::INFO("[Coop] quest {:#x} ({}) stage {} -> {} via {} (native {}, from player {}, {})", m.questFormId, q->formEditorID.c_str(), before, m.stage, how,
                ok, m.senderId, source);
            return true;
        }

        // The snapshot goes out ~2000 stages a second: the server drops anything over 6000/s from one game, and a
        // host with many quests done has thousands of stages.
        void DrainSnapshotOut()
        {
            for (int i = 0; i < 200 && !g_snapshotOut.empty(); ++i) {
                const auto [q, st] = g_snapshotOut.front();
                g_snapshotOut.pop_front();
                SendQuestStage(q, st, false, true);
            }
        }

        void OnQuestSnapshotRequest()
        {
            if (!g_snapshotOut.empty()) { REX::INFO("[Coop] host: quest snapshot already going out ({} left)", g_snapshotOut.size()); return; }
            if (!IsHost()) return;
            auto* dh = RE::TESDataHandler::GetSingleton();
            if (!dh) return;
            uint32_t n = 0;
            uint32_t earlier = 0;
            for (auto* q : dh->GetFormArray<RE::TESQuest>()) {
                if (!IsTrackedQuest(q) || q->currentStage == 0) continue;
                // Every stage done here, in order, then the current one: a guest behind on this quest runs the
                // stages in between too (their items, doors, NPC moves), not just the last (was: current stage only,
                // so a joiner missed everything the earlier stages' scripts did).
                const auto before = g_snapshotOut.size();
                for (uint16_t st : DoneStages(q)) {
                    if (st == q->currentStage || IsLocalQuestStage(q->formEditorID.c_str(), st)) continue;
                    g_snapshotOut.emplace_back(q->GetFormID(), st);
                    ++earlier;
                }
                if (!IsLocalQuestStage(q->formEditorID.c_str(), q->currentStage))
                    g_snapshotOut.emplace_back(q->GetFormID(), q->currentStage);
                else if (IsLocalRelayStage(q->formEditorID.c_str(), q->currentStage))
                    REX::INFO("[QuestSync] host kept {} stage {} local during snapshot", q->formEditorID.c_str(), q->currentStage);
                if (g_snapshotOut.size() != before) ++n;
            }
            REX::INFO("[Coop] host: sent quest snapshot ({} quests, {} earlier stages)", n, earlier);
        }

        // ---------- combat animations (player -> all) ----------

        // Graph events worth replaying on a body: attacks, blocks, aiming, reloads, throws.
        // Movement events are left out (bodies get speed/direction instead).
        bool IsCombatEvent(const std::string& a_ev)
        {
            static const char* kPrefixes[] = { "attack", "meleeattack", "powerattack", "block", "bash", "rifleSighted",
                                               "reload", "throw", "grenade", "Weap" };
            for (const char* p : kPrefixes)
                if (_strnicmp(a_ev.c_str(), p, std::strlen(p)) == 0) return true;
            return false;
        }

        void SendCombatEvents()
        {
            for (auto& ev : PlayerEvents::Drain()) {
                if (!g_settings.combatAnims || !IsCombatEvent(ev)) continue;
                CoopAnimEventMsg msg{};
                strncpy_s(msg.name, ev.c_str(), sizeof(msg.name) - 1);
                Send(MessageType::CoopAnimEvent, msg);
            }
        }

        // Aim/shot/reload starts the body's graph refused (busy drawing the weapon, finishing a
        // landing...): the weapon is put out and the event retried for a moment, or the other
        // player sees no shot and no bullet impact.
        struct AnimRetry { uint32_t pid; std::string name; Clock::time_point since; std::chrono::milliseconds window; };
        std::vector<AnimRetry> g_animRetry;
        constexpr auto kAnimRetryFor = std::chrono::milliseconds(600);

        bool WorthRetry(const char* a_ev)
        {
            return _strnicmp(a_ev, "attackStart", 11) == 0 || _stricmp(a_ev, "rifleSightedStart") == 0 ||
                   _strnicmp(a_ev, "reloadStart", 11) == 0;
        }

        RE::Actor* BodyOfPlayer(uint32_t a_pid)
        {
            for (auto& [pid, bodyId] : GetBodies())
                if (pid == a_pid) return LookupForm<RE::Actor>(bodyId);
            return nullptr;
        }

        void OnAnimEvent(const CoopAnimEventMsg& m)
        {
            char name[sizeof(m.name) + 1]{};
            std::memcpy(name, m.name, sizeof(m.name));
            auto* body = BodyOfPlayer(m.senderId);
            if (!body) return;
            // Draw-and-shoot in one press: WeapEquip and attackStart come before the position packet that says the
            // weapon is out, and the body's own draw was dropped as its AI "drawing against its player" (real
            // test U24: a quarter of the host's shots refused, the first shot of each fight 0.7 s late or lost).
            const bool out = _stricmp(name, "WeapEquip") == 0 || WorthRetry(name);
            if (out || _stricmp(name, "Unequip") == 0) GraphOverride::HoldWantDrawn(body, out);
            // Shots still waiting stay queued (a newer one used to replace them: lost shots); aims are replaced.
            if (WorthRetry(name)) {
                const bool shot = _strnicmp(name, "attackStart", 11) == 0;
                std::erase_if(g_animRetry, [&](auto& r) { return r.pid == m.senderId && (!shot || _strnicmp(r.name.c_str(), "attackStart", 11) != 0); });
                int waiting = 0;
                for (auto& r : g_animRetry) waiting += r.pid == m.senderId;
                if (waiting >= 2)   // two waiting at most: the oldest goes
                    if (auto old = std::find_if(g_animRetry.begin(), g_animRetry.end(), [&](auto& r) { return r.pid == m.senderId; }); old != g_animRetry.end())
                        g_animRetry.erase(old);
            }
            const bool ok = GraphOverride::SendEvent(body, name);
            static int s_logged = 0, s_refused = 0;
            if (s_logged++ < 600) REX::INFO("[Coop] body of player {}: {} -> {}", m.senderId, name, ok);
            if (!ok && WorthRetry(name)) {
                // Draw-and-shoot in one press: the shot comes while the body is still drawing, which
                // takes longer than 0.6 s - that first shot was lost.
                const bool drawing = !body->GetWeaponMagicDrawn();
                if (drawing) body->DrawWeaponMagicHands(true);
                g_animRetry.push_back({ m.senderId, name, Clock::now(), drawing ? std::chrono::milliseconds(1500) : kAnimRetryFor });
                if (s_refused++ < 300) REX::INFO("[Coop] body of player {} refused {} (weapon out {}): retrying", m.senderId, name,
                    body->GetWeaponMagicDrawn());
            }
        }

        void RetryAnimEvents()
        {
            const auto now = Clock::now();
            std::unordered_set<uint32_t> tried;   // oldest first, one per player per tick
            for (auto it = g_animRetry.begin(); it != g_animRetry.end();) {
                if (!tried.insert(it->pid).second) { ++it; continue; }
                auto* body = BodyOfPlayer(it->pid);
                const bool ok = body && GraphOverride::SendEvent(body, it->name.c_str());
                const bool expired = now - it->since > it->window;
                if (ok || expired || !body) {
                    static int s_logged = 0;
                    if (s_logged++ < 300) REX::INFO("[Coop] body of player {}: {} {}", it->pid, it->name, ok ? "accepted on retry" : "dropped");
                    it = g_animRetry.erase(it);
                } else {
                    ++it;
                }
            }
        }

        // ---------- NPC combat animations (owner -> all) ----------
        // NPCs this game runs: their attacks/reloads go out so the copies on other screens play
        // them (they used to glide at the player without biting or shooting). Copies hit for 0.
        void SendNpcCombatEvents()
        {
            auto events = GraphOverride::DrainNpcEvents();
            if (events.empty() || !g_settings.combatAnims) return;
            static int s_logged = 0;
            static std::unordered_map<std::string, Clock::time_point> s_lastIdle;   // "fid/event" -> sent
            const auto now = Clock::now();
            for (auto& [fid, ev] : events) {
                auto* actor = LookupForm<RE::Actor>(fid);
                if (!actor || GetPlayerIdForBody(fid) || actor->IsDisabled() || !Authority::IOwn(actor)) continue;
                if (fid >= DynamicActors::kRuntimeIdStart && DynamicActors::IsMirrorCopy(fid)) continue;
                // Idles: the AI can repeat the same one every frame; once per second per NPC is plenty.
                if (GraphOverride::IsNpcIdleEvent(ev.c_str())) {
                    auto& last = s_lastIdle[std::to_string(fid) + "/" + ev];
                    if (now - last < std::chrono::seconds(1)) continue;
                    last = now;
                    if (s_lastIdle.size() > 2048) s_lastIdle.clear();
                }
                CoopNpcAnimMsg msg{};
                msg.npcFormId = fid;
                strncpy_s(msg.name, ev.c_str(), sizeof(msg.name) - 1);
                Send(MessageType::CoopNpcAnim, msg);
                static int s_idles = 0;
                if (GraphOverride::IsNpcIdleEvent(ev.c_str()) ? s_idles++ < 60 : s_logged++ < 30)
                    REX::INFO("[Coop] our NPC {:#x}: {} sent", fid, ev);
            }
        }

        void OnNpcAnim(const CoopNpcAnimMsg& m)
        {
            char name[sizeof(m.name) + 1]{};
            std::memcpy(name, m.name, sizeof(m.name));
            RE::Actor* npc = DynamicActors::ResolveNpc(m.senderId, m.npcFormId);
            if (!npc || !npc->Get3D() || npc->IsDead(false) || Authority::IOwn(npc) || NpcLife::Paused(npc)) return;
            // Ignore a delayed animation only when both the area election and
            // the currently mirrored state agree on a different sender.
            if (npc->GetFormID() < DynamicActors::kRuntimeIdStart) {
                auto it = g_npcOwners.find(npc->GetFormID());
                if (it != g_npcOwners.end() && it->second.ownerId != m.senderId &&
                    Clock::now() - it->second.at < std::chrono::seconds(2) &&
                    it->second.ownerId == Authority::OwnerOf(Authority::SpaceOf(npc), npc->GetPosition())) return;
            }
            const bool ok = GraphOverride::SendEvent(npc, name);
            static int s_logged = 0, s_idles = 0;
            if (GraphOverride::IsNpcIdleEvent(name) ? s_idles++ < 60 : s_logged++ < 30)
                REX::INFO("[Coop] player {}'s NPC {:#x}: {} -> {}", m.senderId, npc->GetFormID(), name, ok);
        }

        // ---------- locks (player -> all) ----------
        // A door or container someone picked open stayed locked for the other player (and the replayed
        // door opening did nothing). Locks the player touches are watched for a while; a change goes out.
        struct LockWatch { bool locked; Clock::time_point until; bool scanned = false; };
        std::unordered_map<uint32_t, LockWatch> g_lockWatch;

        bool IsLockedNow(RE::TESObjectREFR* ref)
        {
            auto* lock = ref ? ref->GetLock() : nullptr;
            return lock && (lock->flags & 1) != 0;   // REFR_LOCK::Flags::kLocked
        }

        void WatchLock(RE::TESObjectREFR* ref)
        {
            if (!ref || !ref->GetLock() || !IsSyncableRef(ref->GetFormID())) return;
            g_lockWatch[ref->GetFormID()] = { IsLockedNow(ref), Clock::now() + std::chrono::minutes(2), false };
        }

        void PollLocks()
        {
            const auto now = Clock::now();
            // Update 29: every lock near us is watched, not only the ones our player activated. A terminal, a key
            // found later, a quest script or the console unlocked doors that never reached the others (Wars report:
            // "doors unlocked by one player should be unlocked for all").
            static Clock::time_point s_scan{};
            if (now - s_scan > std::chrono::seconds(1)) {
                s_scan = now;
                auto* pl = RE::PlayerCharacter::GetSingleton();
                auto* tes = RE::TES::GetSingleton();
                if (pl && tes && pl->parentCell)
                    tes->ForEachReferenceInRange(pl->GetPosition(), 3000.0f, [&](RE::TESObjectREFR* ref) {
                        if (!ref || !ref->GetLock() || !IsSyncableRef(ref->GetFormID()) || ref->IsDisabled() || !ref->Get3D())
                            return RE::BSContainer::ForEachResult::kContinue;
                        auto* base = ref->GetObjectReference();
                        const auto type = base ? base->GetFormType() : RE::ENUM_FORM_ID::kNONE;
                        if (type != RE::ENUM_FORM_ID::kDOOR && type != RE::ENUM_FORM_ID::kCONT)
                            return RE::BSContainer::ForEachResult::kContinue;
                        auto [w, fresh] = g_lockWatch.try_emplace(ref->GetFormID(), LockWatch{ IsLockedNow(ref), now, true });
                        w->second.until = (std::max)(w->second.until, now + std::chrono::seconds(30));
                        return RE::BSContainer::ForEachResult::kContinue;
                    });
            }
            for (auto it = g_lockWatch.begin(); it != g_lockWatch.end();) {
                auto* ref = LookupForm<RE::TESObjectREFR>(it->first);
                if (!ref || now > it->second.until) { it = g_lockWatch.erase(it); continue; }
                const bool locked = IsLockedNow(ref);
                if (locked != it->second.locked) {
                    it->second.locked = locked;
                    // Found by the area scan (not a lock our player used): only unlocks go out. A quest script or
                    // a cell reset locking a door in our world mustn't lock the others out (review).
                    if (locked && it->second.scanned) { ++it; continue; }
                    CoopLockChangedMsg msg{};
                    msg.refFormId = it->first;
                    msg.locked = locked ? 1 : 0;
                    Send(MessageType::CoopLockChanged, msg);
                    REX::INFO("[Coop] {:#x} {}: sent", it->first, locked ? "locked" : "unlocked");
                }
                ++it;
            }
        }

        void OnLockChanged(const CoopLockChangedMsg& m)
        {
            auto* ref = LookupForm<RE::TESObjectREFR>(m.refFormId);
            auto* lock = ref ? ref->GetLock() : nullptr;
            if (!lock) return;
            const bool want = m.locked != 0;
            if (IsLockedNow(ref) != want) lock->SetLocked(want);
            if (auto it = g_lockWatch.find(m.refFormId); it != g_lockWatch.end()) it->second.locked = want;   // no echo
            g_stats.applied++;
            REX::INFO("[Coop] player {} {} {:#x} (locked here now: {})", m.senderId, want ? "locked" : "unlocked", m.refFormId, IsLockedNow(ref));
        }

        // ---------- doors (everyone -> everyone, open only) ----------
        // Quest scripts open gates only on the game that ran the quest: the host's Diamond City gate
        // stood open while the joiner's stayed shut, and Covenant's opened only for whoever did the
        // quiz (Update 20/21 test). Every game asks about the doors around it; the host answers from its
        // world, other players for doors they have loaded. Only opening and unlocking are copied: one
        // player's progress opens the way for both, and nobody gets shut out by someone else's world.
        struct DoorMismatch { int seen = 0; Clock::time_point at{}; };
        std::unordered_map<uint32_t, DoorMismatch> g_doorMismatch;
        std::unordered_map<uint32_t, Clock::time_point> g_doorsUsed;   // doors our player activated

        bool IsDoorRef(RE::TESObjectREFR* ref)
        {
            auto* base = ref ? ref->GetObjectReference() : nullptr;
            return base && base->GetFormType() == RE::ENUM_FORM_ID::kDOOR;
        }

        uint8_t DoorOpenOf(RE::TESObjectREFR* ref)
        {
            // Load doors don't swing open: only their lock matters.
            if (ref->extraList && ref->extraList->HasType(RE::EXTRA_DATA_TYPE::kTeleport)) return 0;
            using S = RE::BGSOpenCloseForm::OPEN_STATE;
            switch (RE::BGSOpenCloseForm::GetOpenState(ref)) {
            case S::kOpen: return 2;
            case S::kClosed: return 1;
            default: return 0;   // moving, or nothing known
            }
        }

        uint8_t DoorLockedOf(RE::TESObjectREFR* ref) { return ref->GetLock() ? (IsLockedNow(ref) ? 2 : 1) : 0; }

        void AskDoorStates()
        {
            static Clock::time_point s_last{};
            const auto now = Clock::now();
            if (now - s_last < std::chrono::seconds(3)) return;
            s_last = now;
            auto* pl = RE::PlayerCharacter::GetSingleton();
            auto* tes = RE::TES::GetSingleton();
            if (!pl || !tes || !pl->parentCell || NetworkClient::GetInstance().GetRemotePlayers().empty()) return;
            const auto at = pl->GetPosition();
            std::vector<std::pair<float, uint32_t>> near;
            tes->ForEachReferenceInRange(at, 4096.0f, [&](RE::TESObjectREFR* ref) {
                // Only doors that are shut or locked here: an open, unlocked door has nothing to learn.
                if (ref && IsSyncableRef(ref->GetFormID()) && IsDoorRef(ref) && !ref->IsDisabled() &&
                    (DoorOpenOf(ref) == 1 || DoorLockedOf(ref) == 2)) {
                    const auto p = ref->GetPosition();
                    const float dx = p.x - at.x, dy = p.y - at.y, dz = p.z - at.z;
                    near.push_back({ dx * dx + dy * dy + dz * dz, ref->GetFormID() });
                }
                return RE::BSContainer::ForEachResult::kContinue;
            });
            if (near.empty()) return;
            std::sort(near.begin(), near.end());
            CoopDoorStateReqMsg msg{};
            for (auto& [d, fid] : near) {
                if (msg.count >= kMaxDoorsPerMsg) break;
                msg.refs[msg.count++] = fid;
            }
            Send(MessageType::CoopDoorStateReq, msg);
        }

        void OnDoorStateReq(const CoopDoorStateReqMsg& m)
        {
            if (m.senderId == Authority::MyId()) return;
            const bool host = IsHost();
            CoopDoorStateMsg out{};
            out.targetId = m.senderId;
            for (uint32_t i = 0; i < std::min<uint32_t>(m.count, static_cast<uint32_t>(kMaxDoorsPerMsg)); ++i) {
                auto* ref = LookupForm<RE::TESObjectREFR>(m.refs[i]);
                if (!ref || !IsDoorRef(ref) || RE::BGSOpenCloseForm::IsAnimating(ref)) continue;
                const bool loaded = ref->Get3D() != nullptr;
                if (!host && !loaded) continue;   // a guest's save only counts where they are
                CoopDoorEntry e{};
                e.refFormId = m.refs[i];
                e.open = DoorOpenOf(ref);
                e.locked = DoorLockedOf(ref);
                e.pad[0] = loaded ? 1 : 0;   // loaded here: a door the asker used was replayed on it
                if (e.open == 2 || e.locked == 1) out.doors[out.count++] = e;   // only what can open theirs
            }
            if (out.count) Send(MessageType::CoopDoorState, out);
        }

        void OnDoorState(const CoopDoorStateMsg& m)
        {
            if (m.targetId != Authority::MyId()) return;
            const auto now = Clock::now();
            for (uint32_t i = 0; i < std::min<uint32_t>(m.count, static_cast<uint32_t>(kMaxDoorsPerMsg)); ++i) {
                const auto& e = m.doors[i];
                auto* ref = LookupForm<RE::TESObjectREFR>(e.refFormId);
                if (!ref || !IsDoorRef(ref) || RE::BGSOpenCloseForm::IsAnimating(ref)) continue;
                // A door our player used is theirs: opening it was only replayed if the other game has it loaded.
                if (auto u = g_doorsUsed.find(e.refFormId); u != g_doorsUsed.end() &&
                    (now - u->second < std::chrono::seconds(10) || !e.pad[0])) continue;
                const bool open = e.open == 2 && DoorOpenOf(ref) == 1;
                const bool unlock = e.locked == 1 && DoorLockedOf(ref) == 2;
                if (!open && !unlock) continue;
                // Twice in a row (3 s apart): not a door swinging on one side while the other catches up.
                auto& mm = g_doorMismatch[e.refFormId];
                if (now - mm.at > std::chrono::seconds(8)) mm.seen = 0;
                mm.at = now;
                if (++mm.seen < 2) continue;
                g_doorMismatch.erase(e.refFormId);
                if (unlock) {
                    ref->GetLock()->SetLocked(false);
                    if (auto it = g_lockWatch.find(e.refFormId); it != g_lockWatch.end()) it->second.locked = false;   // no echo
                }
                if (open) RE::BGSOpenCloseForm::SetOpenState(ref, true, false);
                g_stats.applied++;
                REX::INFO("[Coop] door {:#x}{}{} as in player {}'s world (loaded there: {})", e.refFormId,
                    open ? " opened" : "", unlock ? " unlocked" : "", m.senderId, e.pad[0] != 0);
            }
        }

        // ---------- world time & weather (host -> all) ----------

        void SendWorldTime()
        {
            auto* cal = RE::Calendar::GetSingleton();
            if (!cal || !cal->gameHour || !cal->gameDay || !cal->gameMonth || !cal->gameYear || !cal->timeScale) return;
            CoopWorldTimeMsg msg{};
            msg.gameHour = cal->gameHour->GetValue();
            msg.gameDay = cal->gameDay->GetValue();
            msg.gameMonth = cal->gameMonth->GetValue();
            msg.gameYear = cal->gameYear->GetValue();
            msg.timeScale = cal->timeScale->GetValue();
            auto* sky = RE::Sky::GetSingleton();
            msg.weatherFormId = sky && sky->currentWeather ? sky->currentWeather->GetFormID() : 0;
            Send(MessageType::CoopWorldTime, msg);
        }

        // The host's latest clock (every 2 s): the menu's "Sync time with host" applies it at once.
        CoopWorldTimeMsg g_hostTime{};
        Clock::time_point g_hostTimeAt{};
        Clock::time_point g_waitAskedAt{};   // a guest's Wait/Sleep went to the host: its old clock isn't applied for a moment

        void ApplyWorldTime(const CoopWorldTimeMsg& m, bool a_force);

        constexpr int kDays[12] = { 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };

        // Back by a_hours (< 24), for a Wars host's own sleep: the same fields as AdvanceClock.
        void RewindClock(float a_hours)
        {
            auto* cal = RE::Calendar::GetSingleton();
            if (!cal || !cal->gameHour || !cal->gameDay || !cal->gameMonth || !cal->gameYear || a_hours <= 0.0f || a_hours >= 24.0f) return;
            if (cal->gameDaysPassed) cal->gameDaysPassed->value -= a_hours / 24.0f;
            float hour = cal->gameHour->value - a_hours;
            if (hour < 0.0f) {
                hour += 24.0f;
                float day = cal->gameDay->value - 1.0f, month = cal->gameMonth->value, year = cal->gameYear->value;
                if (day < 1.0f) {
                    if (--month < 0.0f) { month = 11.0f; --year; }
                    day = static_cast<float>(kDays[std::clamp(static_cast<int>(month), 0, 11)]);
                }
                cal->gameDay->value = day;
                cal->gameMonth->value = month;
                cal->gameYear->value = year;
            }
            cal->gameHour->value = hour;
        }

        // Moves the calendar on by a_hours (< 24): hour, day, month, year and the days-passed counter together.
        void AdvanceClock(float a_hours)
        {
            auto* cal = RE::Calendar::GetSingleton();
            if (!cal || !cal->gameHour || !cal->gameDay || !cal->gameMonth || !cal->gameYear || a_hours <= 0.0f || a_hours >= 24.0f) return;
            if (cal->gameDaysPassed) cal->gameDaysPassed->value += a_hours / 24.0f;
            float hour = cal->gameHour->value + a_hours;
            if (hour >= 24.0f) {
                hour -= 24.0f;
                float day = cal->gameDay->value + 1.0f, month = cal->gameMonth->value, year = cal->gameYear->value;
                if (day > kDays[std::clamp(static_cast<int>(month), 0, 11)]) {
                    day = 1.0f;
                    if (++month > 11.0f) { month = 0.0f; ++year; }
                }
                cal->gameDay->value = day;
                cal->gameMonth->value = month;
                cal->gameYear->value = year;
            }
            cal->gameHour->value = hour;
        }

        // A shared world's clock never stops: the host's game stood still in its Pip-Boy, so the time it missed is
        // added afterwards (the guests' clocks ran on meanwhile and aren't pulled back). A guest's Wait/Sleep asks
        // the host to move everyone's clock (it was undone by the next correction before, Update 26).
        void SyncPausesAndWaits()
        {
            // Ticks run under the Pip-Boy too: the pause is added up and applied once, when the menu closes.
            static double s_paused = 0.0;
            s_paused += WorldPause::TakePausedSeconds();
            const float waited = WorldPause::TakeWaitedHours();
            auto* cal = RE::Calendar::GetSingleton();
            if (!cal || !cal->timeScale || !g_settings.worldTime) return;
            const bool others = !NetworkClient::GetInstance().GetRemotePlayers().empty();
            // Wars runs in survival, whose hunger and thirst count every game hour that passes: one player's sleep
            // moving everyone's clock would starve the others (and each extra player would speed it up). A sleeper
            // keeps what the game gave them on waking, and their clock goes back to everyone's: a guest's by the next
            // correction from the host, the host's here, before its next clock goes out.
            if (Wars::Live() && waited > 0.0f) {
                if (others) {
                    if (IsHost()) RewindClock(waited);
                    REX::INFO("[Wars] we slept {:.1f} h: the others' clock stays where it is", waited);
                }
                return;
            }
            if (IsHost()) {
                if (WorldPause::LocalPaused()) return;
                const double paused = std::exchange(s_paused, 0.0);
                const float hours = static_cast<float>(paused) * cal->timeScale->value / 3600.0f;
                if (others && hours > 0.005f) {
                    AdvanceClock(hours);
                    REX::INFO("[Coop] our game was paused {:.1f} s: clock moved on {:.0f} game min for everyone", paused, hours * 60.0f);
                    SendWorldTime();
                }
            } else if (others && waited > 0.0f) {
                CoopWorldTimeMsg msg{};
                msg.gameHour = cal->gameHour->value;
                msg.gameDay = cal->gameDay->value;
                msg.gameMonth = cal->gameMonth->value;
                msg.gameYear = cal->gameYear->value;
                msg.timeScale = cal->timeScale->value;
                Send(MessageType::CoopWorldTime, msg);
                g_waitAskedAt = Clock::now();
                REX::INFO("[Coop] we waited {:.1f} h: asked the host to move the clock for everyone", waited);
            }
        }

        void OnWorldTime(const CoopWorldTimeMsg& m)
        {
            if (m.senderId == Authority::MyId()) return;
            if (IsHost()) {
                // Only guests' Wait/Sleep sends a clock to the host: move ours on to it (forward only, within a day).
                auto* cal = RE::Calendar::GetSingleton();
                if (!g_settings.worldTime || !cal || !cal->gameHour) return;
                float dh = std::fmod(m.gameHour - cal->gameHour->value + 48.0f, 24.0f);
                if (dh < 0.2f || dh > 23.5f) return;
                AdvanceClock(dh);
                REX::INFO("[Coop] player {} waited/slept: clock moved on {:.1f} h for everyone", m.senderId, dh);
                SendWorldTime();
                return;
            }
            g_hostTime = m;
            g_hostTimeAt = Clock::now();
            // Mid-sleep in Wars: the correction waits until we're up, or it would undo the sleep as it runs.
            if (auto* ui = RE::UI::GetSingleton(); Wars::Live() && ui && ui->GetMenuOpen("SleepWaitMenu")) return;
            // Not while the host's game stands still in a menu (it catches up after) or our Wait is on its way.
            if (Authority::IsPaused(Authority::HostId()) || Clock::now() - g_waitAskedAt < std::chrono::seconds(4)) return;
            ApplyWorldTime(m, false);
        }

        void ApplyWorldTime(const CoopWorldTimeMsg& m, bool a_force)
        {
            auto* cal = RE::Calendar::GetSingleton();
            if (!cal || !cal->gameHour || !cal->gameDay || !cal->gameMonth || !cal->gameYear || !cal->timeScale) return;

            // Only step the clock when it has drifted (> 3 game minutes): both games run the same
            // time scale, so small differences are just message latency.
            float diff = std::fabs(cal->gameHour->value - m.gameHour);
            diff = std::min(diff, 24.0f - diff);   // 23:59 vs 00:01 is 2 minutes apart
            const bool newDate = cal->gameDay->value != m.gameDay || cal->gameMonth->value != m.gameMonth ||
                                 cal->gameYear->value != m.gameYear;
            if (a_force || diff > 0.05f || newDate) {
                static bool s_logged = false;
                if (!s_logged || diff > 0.5f || a_force) {
                    s_logged = true;
                    REX::INFO("[Coop] clock {:.2f}h -> host {:.2f}h (day {}/{}/{})", cal->gameHour->value, m.gameHour,
                        m.gameMonth + 1, m.gameDay, m.gameYear);
                }
                // GameDaysPassed moves with the hour: the guest joined at midnight, the clock said
                // the host's 6 am, and the sky stayed night all session. Only the time of day (+-12 h): the two
                // saves' dates differ by weeks, and moving by that sent the counter below zero.
                float dh = m.gameHour - cal->gameHour->value;
                if (dh > 12.0f) dh -= 24.0f;
                if (dh < -12.0f) dh += 24.0f;
                if (cal->gameDaysPassed) cal->gameDaysPassed->value += dh / 24.0f;
                cal->gameHour->value = m.gameHour;
                cal->gameDay->value = m.gameDay;
                cal->gameMonth->value = m.gameMonth;
                cal->gameYear->value = m.gameYear;
            }
            cal->timeScale->value = m.timeScale;

            // Weather: only outdoors (interiors have their own lighting); fade to the host's.
            auto* player = RE::PlayerCharacter::GetSingleton();
            auto* cell = player ? player->parentCell : nullptr;
            auto* sky = RE::Sky::GetSingleton();
            if (!m.weatherFormId || !sky || !cell || cell->IsInterior()) return;
            if (!a_force && sky->currentWeather && sky->currentWeather->GetFormID() == m.weatherFormId) return;
            if (auto* weather = LookupForm<RE::TESWeather>(m.weatherFormId)) {
                sky->ForceWeather(weather, false);
                REX::INFO("[Coop] weather -> host's {:#x}", m.weatherFormId);
            }
        }

        // ---------- event sinks ----------

        // ---------- dropped items (trading by dropping) ----------
        // A drop is named by (owner player id, the dropped ref's FormID in the owner's game).
        // Each other game puts its own copy on the ground; whoever picks one up gets the item and
        // every other copy, the owner's original included, is removed. No duplicates.
        struct DropKey {
            uint32_t owner, ref;
            bool operator==(const DropKey&) const = default;
        };
        struct DropKeyHash {
            size_t operator()(const DropKey& k) const { return (size_t(k.owner) << 32) ^ k.ref; }
        };
        struct DropCopy { uint32_t id; RE::ObjectRefHandle handle; };
        struct IncomingDrop { CoopItemDroppedMsg msg; Clock::time_point received; };
        std::unordered_map<DropKey, IncomingDrop, DropKeyHash> g_incomingDrops;  // game thread only
        std::unordered_map<DropKey, DropCopy, DropKeyHash> g_dropCopies;
        std::unordered_map<uint32_t, DropKey> g_dropByLocalRef;            // our copy -> remote drop
        std::unordered_map<uint32_t, RE::ObjectRefHandle> g_myDrops;       // originals, protected against FormID reuse

        // Scripted RemoveItem and a real drop can both report player -> 0 with a valid ref.
        // Events may run on the VM thread. Only inspect the world on the game thread.
        struct PendingDrop {
            uint64_t session, ticket;
            uint32_t item, space;
            int32_t count;
            Clock::time_point since;
            RE::ObjectRefHandle handle{};
            bool pinned = false;
            bool observed = false;
        };
        std::mutex g_dropLock;
        std::unordered_map<uint32_t, PendingDrop> g_pendingDrops;

        void QueueDrop(const RE::TESContainerChangedEvent& e, uint64_t session)
        {
            const auto space = Authority::LocalSpaceAtomic();
            if (!session || !space || !e.referenceFormID || !e.baseObjectFormID || e.itemCount <= 0) return;
            std::scoped_lock lock(g_dropLock);
            static uint64_t ticket = 0;
            if (g_pendingDrops.size() < 64)
                g_pendingDrops.try_emplace(e.referenceFormID, PendingDrop{ session, ++ticket,
                    e.baseObjectFormID, space, e.itemCount, Clock::now() });
        }

        void CancelPendingDrop(uint32_t fid)
        {
            std::scoped_lock lock(g_dropLock);
            g_pendingDrops.erase(fid);
        }

        void ClearPendingDrops()
        {
            std::scoped_lock lock(g_dropLock);
            g_pendingDrops.clear();
        }

        void ResetDrops()
        {
            ClearPendingDrops();
            g_myDrops.clear();
            g_dropByLocalRef.clear();
            g_dropCopies.clear();
            g_incomingDrops.clear();
        }

        bool OnGround(RE::TESObjectREFR* ref, RE::PlayerCharacter* player, uint32_t space)
        {
            auto* cell = ref->GetParentCell();
            if (!cell || !cell->IsAttached() || !ref->Get3D() || Authority::SpaceOf(ref) != space ||
                !(ref->GetPosition().GetDistance(player->GetPosition()) <= 512.0f)) return false;
            // A stale parent cell alone doesn't mean the item is still in the world.
            bool present = false;
            cell->ForEachReference([&](RE::TESObjectREFR* other) {
                if (other != ref) return RE::BSContainer::ForEachResult::kContinue;
                present = true;
                return RE::BSContainer::ForEachResult::kStop;
            });
            return present;
        }

        void CheckPendingDrops(uint64_t session)
        {
            std::vector<std::pair<uint32_t, PendingDrop>> pending;
            {
                std::scoped_lock lock(g_dropLock);
                if (g_pendingDrops.empty()) return;
                pending.assign(g_pendingDrops.begin(), g_pendingDrops.end());
            }
            const auto now = Clock::now();
            auto* player = RE::PlayerCharacter::GetSingleton();
            const auto space = Authority::LocalSpace();
            for (auto& [fid, p] : pending) {
                const bool current = player && session == p.session && space == p.space &&
                    now - p.since < std::chrono::seconds(2);
                auto* ref = current ? LookupForm<RE::TESObjectREFR>(fid) : nullptr;
                auto* base = ref ? ref->GetObjectReference() : nullptr;
                auto own = g_myDrops.find(fid);
                const bool valid = base && base->GetFormID() == p.item && !ref->IsDeleted() && !ref->IsDisabled() &&
                    (!p.pinned || p.handle.get().get() == ref) &&
                    (own == g_myDrops.end() || own->second.get().get() != ref);
                const bool grounded = valid && OnGround(ref, player, space);
                // Allow time for 3D to attach. Require the same live reference on two consecutive ticks.
                if (valid && !p.pinned) p.handle = ref->GetHandle();
                {
                    std::scoped_lock lock(g_dropLock);
                    auto it = g_pendingDrops.find(fid);
                    if (it == g_pendingDrops.end() || it->second.ticket != p.ticket) continue; // picked up or replaced
                    if (valid && !(p.observed && grounded)) {
                        it->second.handle = p.handle;
                        it->second.pinned = true;
                        it->second.observed = grounded;
                        continue;
                    }
                    g_pendingDrops.erase(it);
                }
                if (!grounded) {
                    static unsigned skipped = 0;
                    if (skipped++ < 40)
                        REX::INFO("[Coop] skipped unconfirmed drop {:08X} x{} ref {:#x}", p.item, p.count, fid);
                    continue;
                }
                const auto at = ref->GetPosition();
                CoopItemDroppedMsg msg{};
                msg.refFormId = fid;
                msg.itemFormId = p.item;
                msg.count = p.count;
                msg.x = at.x; msg.y = at.y; msg.z = at.z;
                msg.space = space;
                msg.numMods = ReadMods(ref->extraList.get(), msg.mods);
                if (NetworkClient::GetInstance().ActiveSession() != session) continue;
                Send(MessageType::CoopItemDropped, msg);
                if (auto it = g_dropByLocalRef.find(fid); it != g_dropByLocalRef.end()) {
                    g_dropCopies.erase(it->second);
                    g_dropByLocalRef.erase(it);
                }
                g_myDrops[fid] = p.handle;
                REX::INFO("[Coop] dropped {:08X} x{} as {:#x} ({} mods): sent", p.item, p.count, fid, msg.numMods);
            }
        }

        // A remote drop must never pass through an inventory. Removing by base
        // form can select the receiver's equipped gun instead of the new stack.
        void OnItemDropped(const CoopItemDroppedMsg& m, Clock::time_point received)
        {
            if (!m.senderId || m.senderId == NetworkClient::GetInstance().GetPlayerId() ||
                !m.refFormId || !m.itemFormId || !m.space || m.count <= 0 || m.count > INT16_MAX ||
                m.numMods > kMaxItemMods || !std::isfinite(m.x) || !std::isfinite(m.y) || !std::isfinite(m.z)) return;
            const DropKey key{ m.senderId, m.refFormId };
            if (g_dropCopies.contains(key) || g_incomingDrops.size() >= 64) return;
            g_incomingDrops.try_emplace(key, IncomingDrop{ m, received });
        }

        bool DroppableForm(RE::ENUM_FORM_ID type)
        {
            using T = RE::ENUM_FORM_ID;
            switch (type) {
            case T::kARMO: case T::kWEAP: case T::kAMMO: case T::kALCH:
            case T::kMISC: case T::kBOOK: case T::kKEYM: case T::kNOTE:
            case T::kINGR: case T::kSLGM:
                return true;
            default:
                return false;
            }
        }

        void PlaceDrop(const DropKey& key, const CoopItemDroppedMsg& m, RE::TESObjectCELL* cell)
        {
            auto* obj = LookupForm<RE::TESBoundObject>(m.itemFormId);
            auto* dh = RE::TESDataHandler::GetSingleton();
            if (!obj || !DroppableForm(obj->GetFormType()) || !dh) return;
            RE::NEW_REFR_DATA data;
            data.object = obj;
            data.location = { m.x, m.y, m.z };
            data.direction = { 0.0f, 0.0f, 0.0f };
            if (cell->IsInterior()) data.interior = cell;
            else data.world = cell->worldSpace;
            auto handle = dh->CreateReferenceAtLocation(data);
            auto ref = handle.get();
            if (!ref) {
                REX::WARN("[Drop] could not place {:08X} from player {}", m.itemFormId, m.senderId);
                return;
            }
            if (m.count > 1) {
                if (!ref->extraList) {
                    ref->Disable();
                    ref->SetDelete(true);
                    return;
                }
                ref->extraList->SetCount(static_cast<int16_t>(m.count));
            }
            const auto id = ref->GetFormID();
            CancelPendingDrop(id);
            g_myDrops.erase(id);
            if (auto it = g_dropByLocalRef.find(id); it != g_dropByLocalRef.end()) {
                g_dropCopies.erase(it->second);
                g_dropByLocalRef.erase(it);
            }
            ApplyMods(ref.get(), m.mods, m.numMods);
            g_dropCopies[key] = { id, handle };
            g_dropByLocalRef[id] = key;
            g_stats.applied++;
            REX::INFO("[Drop] world copy {:#x} for player {} drop {:#x} item {:08X} x{}", id, m.senderId, m.refFormId, m.itemFormId, m.count);
        }

        // Drain only after all pickups in this inbox have cancelled pending
        // copies. Time spent in loading screens counts against the deadline.
        void PlaceNearbyDrops(uint64_t session)
        {
            if (g_incomingDrops.empty()) return;
            const auto now = Clock::now();
            auto* player = RE::PlayerCharacter::GetSingleton();
            auto* cell = player ? player->GetParentCell() : nullptr;
            const auto space = Authority::LocalSpace();
            const bool ready = space && cell && cell->IsAttached() && !Explosions::Transitioning();
            auto& net = NetworkClient::GetInstance();
            unsigned budget = 4;
            for (auto it = g_incomingDrops.begin(); it != g_incomingDrops.end();) {
                const auto& m = it->second.msg;
                if (now - it->second.received > std::chrono::seconds(15) || (ready && space != m.space)) {
                    REX::INFO("[Drop] skipped stale or wrong space from player {} item {:08X}", m.senderId, m.itemFormId);
                    it = g_incomingDrops.erase(it);
                    continue;
                }
                const RE::NiPoint3 at{ m.x, m.y, m.z };
                if (!ready || !budget || !(at.GetDistance(player->GetPosition()) <= Range::BodySpawn())) {
                    ++it;
                    continue;
                }
                if (net.ActiveSession() != session) {
                    g_incomingDrops.clear();
                    return;
                }
                PlaceDrop(it->first, m, cell);
                it = g_incomingDrops.erase(it);
                --budget;
            }
        }

        void RemoveDropRef(uint32_t fid)
        {
            auto* ref = LookupForm<RE::TESObjectREFR>(fid);
            if (!ref || ref->IsDisabled()) return;
            ref->Disable();
            ref->SetDelete(true);
        }

        void OnDropTaken(const CoopDropTakenMsg& m)
        {
            const DropKey key{ m.ownerId, m.ownerRefFormId };
            g_incomingDrops.erase(key);
            if (m.ownerId == NetworkClient::GetInstance().GetPlayerId()) {
                if (auto own = g_myDrops.find(m.ownerRefFormId); own != g_myDrops.end()) {
                    auto original = own->second.get();
                    g_myDrops.erase(own);
                    if (original && original->GetFormID() == m.ownerRefFormId &&
                        original.get() == LookupForm<RE::TESObjectREFR>(m.ownerRefFormId)) RemoveDropRef(m.ownerRefFormId);
                }
                REX::INFO("[Coop] player {} picked up our drop {:#x}", m.senderId, m.ownerRefFormId);
            } else if (auto it = g_dropCopies.find(key); it != g_dropCopies.end()) {
                const auto copy = it->second;
                g_dropByLocalRef.erase(copy.id);
                g_dropCopies.erase(it);
                auto ref = copy.handle.get();
                if (ref && ref.get() == LookupForm<RE::TESObjectREFR>(copy.id)) {
                    RemoveDropRef(copy.id);
                    REX::INFO("[Coop] player {} picked up player {}'s drop: our copy removed", m.senderId, m.ownerId);
                }
            }
            g_stats.applied++;
        }

        class ContainerSink final : public RE::BSTEventSink<RE::TESContainerChangedEvent>
        {
        public:
            RE::BSEventNotifyControl ProcessEvent(const RE::TESContainerChangedEvent& e,
                RE::BSTEventSource<RE::TESContainerChangedEvent>*) override
            {
                auto& net = NetworkClient::GetInstance();
                if (!net.IsConnected() || !g_settings.items || g_hostMismatch) return RE::BSEventNotifyControl::kContinue;

                if (e.referenceFormID && e.newContainerFormID) CancelPendingDrop(e.referenceFormID);
                if (e.newContainerFormID == kPlayerRefId && e.oldContainerFormID == 0)
                    REX::INFO("[Coop] picked up {:08X} x{} (ref {:#x})", e.baseObjectFormID, e.itemCount, e.referenceFormID);
                if (e.oldContainerFormID == kPlayerRefId && e.newContainerFormID == 0 && e.referenceFormID) {
                    QueueDrop(e, net.ActiveSession());
                } else if (e.newContainerFormID == kPlayerRefId && e.oldContainerFormID == 0 &&
                    IsSyncableRef(e.referenceFormID)) {
                    CoopWorldRefTakenMsg msg{};
                    msg.refFormId = e.referenceFormID;
                    Send(MessageType::CoopWorldRefTaken, msg);
                } else if (uint32_t owner = 0, ref = 0; e.newContainerFormID == kPlayerRefId && e.oldContainerFormID &&
                                                         NameRef(e.oldContainerFormID, owner, ref)) {
                    CoopContainerChangeMsg msg{};
                    msg.containerFormId = ref;
                    msg.ownerId = owner;
                    msg.itemFormId = e.baseObjectFormID;
                    msg.count = -e.itemCount;
                    SendContainerChange(e.oldContainerFormID, msg);
                } else if (e.oldContainerFormID == kPlayerRefId && e.newContainerFormID && NameRef(e.newContainerFormID, owner, ref)) {
                    CoopContainerChangeMsg msg{};
                    msg.containerFormId = ref;
                    msg.ownerId = owner;
                    msg.itemFormId = e.baseObjectFormID;
                    msg.count = e.itemCount;
                    msg.numMods = ReadMovedStackMods(LookupForm<RE::TESObjectREFR>(e.newContainerFormID), e.baseObjectFormID, e.uniqueID, msg.mods);
                    if (msg.numMods)
                        REX::INFO("[Coop] put {:08X} x{} with {} mod(s) into {:#x}: sent", e.baseObjectFormID, e.itemCount, msg.numMods, e.newContainerFormID);
                    SendContainerChange(e.newContainerFormID, msg);
                }
                return RE::BSEventNotifyControl::kContinue;
            }
        };

        // A client opening a container (or a corpse) asks its owner for the current contents.
        // leveled loot is rolled per machine when a cell first loads, so contents can differ.
        class ActivateSink final : public RE::BSTEventSink<RE::TESActivateEvent>
        {
        public:
            RE::BSEventNotifyControl ProcessEvent(const RE::TESActivateEvent& e,
                RE::BSTEventSource<RE::TESActivateEvent>*) override
            {
                auto& net = NetworkClient::GetInstance();
                if (!net.IsConnected()) return RE::BSEventNotifyControl::kContinue;
                auto* target = e.objectActivated.get();
                auto* by = e.actionRef.get();
                if (!target || !by || by->GetFormID() != kPlayerRefId) return RE::BSEventNotifyControl::kContinue;
                Activity::NoteFrameActivation(target);
                if (g_settings.building && !g_hostMismatch) Workshop::OnLocalActivate(target);
                if (g_settings.items && !g_hostMismatch) WatchLock(target);
                if (IsDoorRef(target)) g_doorsUsed[target->GetFormID()] = Clock::now();
                if (!g_settings.items) return RE::BSEventNotifyControl::kContinue;
                const uint32_t fid = target->GetFormID();
                CancelPendingDrop(fid);
                if (auto it = g_myDrops.find(fid); it != g_myDrops.end() && it->second.get().get() != target)
                    g_myDrops.erase(it);
                if (auto it = g_dropByLocalRef.find(fid); it != g_dropByLocalRef.end()) {
                    auto copy = g_dropCopies.find(it->second);
                    if (copy == g_dropCopies.end() || copy->second.handle.get().get() != target) {
                        g_dropCopies.erase(it->second);
                        g_dropByLocalRef.erase(it);
                    }
                }
                // Picking up a dropped item: the container event that follows has no reference
                // (the item merges into the inventory), so the activation is where we know which.
                if (g_myDrops.count(fid) || g_dropByLocalRef.count(fid)) {
                    CoopDropTakenMsg msg{};
                    if (auto it = g_dropByLocalRef.find(fid); it != g_dropByLocalRef.end()) {
                        msg.ownerId = it->second.owner;
                        msg.ownerRefFormId = it->second.ref;
                        g_dropCopies.erase(it->second);
                        g_dropByLocalRef.erase(it);
                    } else {
                        msg.ownerId = net.GetPlayerId();
                        msg.ownerRefFormId = fid;
                        g_myDrops.erase(fid);
                    }
                    Send(MessageType::CoopDropTaken, msg);
                    REX::INFO("[Coop] picked up player {}'s drop {:#x}: sent", msg.ownerId, msg.ownerRefFormId);
                    return RE::BSEventNotifyControl::kContinue;
                }
                uint32_t owner = 0, ref = 0;
                if (!NameRef(fid, owner, ref)) return RE::BSEventNotifyControl::kContinue;

                if (!IsLootTarget(target)) return RE::BSEventNotifyControl::kContinue;
                // What's already inside isn't what we'll put in (ReadMovedStackMods).
                if (auto* inv = target->inventoryList)
                    for (auto& item : inv->data)
                        if (item.object)
                            for (auto* st = item.stackData.get(); st; st = st->nextStack.get())
                                if (st->extra) g_reportedStacks[(static_cast<uint64_t>(fid) << 32) | item.object->GetFormID()].insert(st->extra.get());

                RequestContainer(target, owner, ref);
                return RE::BSEventNotifyControl::kContinue;
            }
        };

        // ---------- player vitals (name tags) ----------
        struct Vitals { float health = 0, maxHealth = 0; bool dead = false; };
        std::mutex g_vitalsMutex;   // read by the HUD on the render thread
        std::unordered_map<uint32_t, Vitals> g_vitals;

        void SendOwnVitals()
        {
            static Clock::time_point s_last{};
            static float s_lastHealth = -1.0f;
            auto* pl = RE::PlayerCharacter::GetSingleton();
            auto* hp = HealthAV();
            if (!pl || !hp) return;
            const float cur = pl->GetActorValue(*hp), max = pl->GetPermanentActorValue(*hp);
            const auto now = Clock::now();
            // Twice a second, and at once when it changes by a point or more.
            if (now - s_last < std::chrono::milliseconds(500) && std::fabs(cur - s_lastHealth) < 1.0f) return;
            s_last = now;
            s_lastHealth = cur;
            CoopPlayerVitalsMsg msg{};
            msg.health = cur;
            msg.maxHealth = max;
            msg.dead = pl->IsDead(false) ? 1 : 0;
            Send(MessageType::CoopPlayerVitals, msg);
        }

        // A real attack on a remote player's body (an actor's hit, not a physics bump): forward the
        // damage the engine computed for it to that player, once per hit.
        

        // Our player, or a companion following our player in our own game (Dogmeat, Piper...). Their hits on an
        // NPC another game runs went nowhere: the copy's health is the owner's, so a companion's bites and
        // shots did nothing to the other player's enemies.
        // A copy of an NPC another player's game runs (its hits count there, not here).
        bool IsMirroredNpc(uint32_t fid)
        {
            auto o = g_npcOwners.find(fid);
            if (o != g_npcOwners.end() && Clock::now() - o->second.at < std::chrono::seconds(2)) return true;
            // Paused mirrors have no incoming hit route. Their late outgoing
            // attacks must still be filtered until the mirror is released.
            return NpcLife::Paused(LookupForm<RE::Actor>(fid));
        }

        bool IsOurSide(RE::TESObjectREFR* cause)
        {
            if (!cause) return false;
            const uint32_t fid = cause->GetFormID();
            if (fid == kPlayerRefId) return true;
            auto* a = cause->As<RE::Actor>();
            if (!a || GetPlayerIdForBody(fid)) return false;
            if (IsMirroredNpc(fid)) return false;   // a copy of someone else's companion: theirs counts in their game
            static auto* s_companions = LookupForm<RE::TESFaction>(0x00023C01);   // CurrentCompanionFaction
            return s_companions && a->IsInFaction(s_companions);
        }

        // A body's replayed shot (0 damage, for show) that hit an NPC who isn't against us: in Fallout 4 even
        // that counts as an attack by the player's side. Preston turned on the host in the
        // museum, and the quest couldn't go on. Calmed in Tick if it picked a fight with one of us.
        std::vector<std::pair<uint32_t, Clock::time_point>> g_bodyHitNpcs;

        void CalmBodyHitNpcs()
        {
            auto* pl = RE::PlayerCharacter::GetSingleton();
            const auto now = Clock::now();
            for (auto it = g_bodyHitNpcs.begin(); it != g_bodyHitNpcs.end();) {
                auto* a = LookupForm<RE::Actor>(it->first);
                auto target = a && a->IsInCombat() ? a->currentCombatTarget.get() : RE::NiPointer<RE::Actor>{};
                const bool onUs = target && (target.get() == pl || GetPlayerIdForBody(target->GetFormID()));
                if (onUs) {
                    a->StopCombat();
                    REX::INFO("[Coop] NPC {:#x} turned on {:#x} after a body's replayed shot hit it: calmed", it->first, target->GetFormID());
                }
                if (onUs || !a || now - it->second > std::chrono::seconds(6)) it = g_bodyHitNpcs.erase(it);
                else ++it;
            }
        }

        class HitSink final : public RE::BSTEventSink<RE::TESHitEvent>
        {
        public:
            RE::BSEventNotifyControl ProcessEvent(const RE::TESHitEvent& e, RE::BSTEventSource<RE::TESHitEvent>*) override
            {
                if (!g_settings.combat || !NetworkClient::GetInstance().IsConnected()) return RE::BSEventNotifyControl::kContinue;
                // On this runtime bullet hits arrive with empty target/cause pointers; who hit whom
                // is in the hit data's handles (aggressor / target) instead.
                RE::NiPointer<RE::TESObjectREFR> targetPtr = e.target;
                RE::NiPointer<RE::TESObjectREFR> causePtr = e.cause;
                RE::NiPointer<RE::Actor> hdTarget, hdAggressor;
                if (e.usesHitData) {
                    if (!targetPtr) { hdTarget = e.hitData.target.get(); targetPtr.reset(hdTarget.get()); }
                    if (!causePtr) { hdAggressor = e.hitData.aggressor.get(); causePtr.reset(hdAggressor.get()); }
                }
                auto* target = targetPtr.get();
                auto* cause = causePtr.get();
                if (target && target == RE::PlayerCharacter::GetSingleton() && e.usesHitData &&
                    e.hitData.flags.all(RE::HitData::Flag::kExplosion)) {
                    const auto at = target->GetPosition();
                    REX::INFO("[Explosions] local hit {:.1f} cause {:#x} at {:.0f} {:.0f} {:.0f}",
                        e.hitData.healthDamage, cause ? cause->GetFormID() : 0u, at.x, at.y, at.z);
                }
                if (g_settings.hitTrace && (cause == RE::PlayerCharacter::GetSingleton() ||
                        (target && GetPlayerIdForBody(target->GetFormID())))) {
                    REX::INFO("[HitTrace] target {:#x} cause {:#x} usesHitData {} health {:.1f} flags {:#x}",
                        target ? target->GetFormID() : 0u, cause ? cause->GetFormID() : 0u, e.usesHitData,
                        e.usesHitData ? e.hitData.healthDamage : -1.0f, e.usesHitData ? static_cast<uint32_t>(e.hitData.flags.underlying()) : 0u);
                }
                if (auto* pl = RE::PlayerCharacter::GetSingleton(); target && cause && target != pl && GetPlayerIdForBody(cause->GetFormID()) &&
                        !GetPlayerIdForBody(target->GetFormID()) && !IsMirroredNpc(target->GetFormID())) {
                    auto* npc = target->As<RE::Actor>();
                    if (npc && !npc->IsDead(false) && !npc->GetHostileToActor(pl) && g_bodyHitNpcs.size() < 64)
                        g_bodyHitNpcs.emplace_back(npc->GetFormID(), Clock::now());
                }
                // A body's replayed shot hit our player. The real hit (if any) is the shooter's own and
                // reaches us as CoopPlayerDamage; this copy is for show: give the health back.
                if (auto* pl = RE::PlayerCharacter::GetSingleton(); target == pl && cause && GetPlayerIdForBody(cause->GetFormID())) {
                    const float back = e.usesHitData ? e.hitData.healthDamage : 0.0f;
                    if (back > 0.0f) if (auto* hp = HealthAV()) pl->RestoreActorValue(*hp, back);
                    static int s_logged = 0;
                    if (s_logged++ < 30) REX::INFO("[Coop] body {:#x}'s replayed shot hit us for {:.1f}: given back", cause->GetFormID(), back);
                    return RE::BSEventNotifyControl::kContinue;
                }
                // A copy of another player's NPC hit us: its owner's game decides what its attacks do and
                // sends the real hit (CoopPlayerDamage). Counting this one too hurt twice.
                if (auto* pl = RE::PlayerCharacter::GetSingleton(); target == pl && cause && cause != pl &&
                        e.usesHitData && !e.hitData.flags.all(RE::HitData::Flag::kExplosion) && IsMirroredNpc(cause->GetFormID())) {
                    const float back = e.hitData.healthDamage;
                    if (back > 0.0f) if (auto* hp = HealthAV()) pl->RestoreActorValue(*hp, back);
                    static int s_mirrorBack = 0;
                    if (s_mirrorBack++ < 30) REX::INFO("[Coop] mirrored NPC {:#x}'s replayed attack hit us for {:.1f}: given back (its owner sends the real hit)", cause->GetFormID(), back);
                    return RE::BSEventNotifyControl::kContinue;
                }
                // Explosions are set off again in every nearby game (Explosions.cpp), and each game
                // hurts its own player with them: a blast on a body here must not count again.
                const bool blast = !e.usesHitData || e.hitData.flags.all(RE::HitData::Flag::kExplosion);
                if (target && blast && GetPlayerIdForBody(target->GetFormID())) return RE::BSEventNotifyControl::kContinue;
                if (!target || !cause || cause == target || !cause->As<RE::Actor>()) return RE::BSEventNotifyControl::kContinue;
                const float dmg = e.usesHitData ? e.hitData.healthDamage : 0.0f;
                const uint32_t pid = GetPlayerIdForBody(target->GetFormID());
                if (!pid) {
                    // Our player hit an NPC someone else's game runs: that game applies the hit.
                    // (Measuring the copy's health drops sent phantom hits whenever the copy
                    // couldn't reach the owner's health, e.g. a different max.)
                    // Not mirrored any more (its area became ours, or the owner stopped sending it): the hit
                    // already counted here, forwarding it to the old owner would land on a copy.
                    auto it = g_npcOwners.find(target->GetFormID());
                    if (it == g_npcOwners.end() || Clock::now() - it->second.at > std::chrono::seconds(1) ||
                        !IsOurSide(cause) || dmg <= 0.0f)
                        return RE::BSEventNotifyControl::kContinue;
                    // A blast is set off again in the owner's game (Explosions.cpp) and hurts the real NPC
                    // there: forwarding our copy's blast damage too counted every grenade twice.
                    if (blast) return RE::BSEventNotifyControl::kContinue;
                    CoopNpcDamageMsg msg{};
                    msg.ownerId = it->second.ownerId;
                    msg.npcFormId = it->second.formId;
                    msg.damage = dmg;
                    Send(MessageType::CoopNpcDamage, msg);
                    g_stats.damageForwarded++;
                    g_ourHitAt[target->GetFormID()] = Clock::now();
                    REX::INFO("[Coop] {} hit player {}'s NPC {:#x} for {:.1f}: forwarded",
                        cause->GetFormID() == kPlayerRefId ? "we" : "our companion", msg.ownerId, msg.npcFormId, dmg);
                    return RE::BSEventNotifyControl::kContinue;
                }
                if (dmg <= 0.0f) return RE::BSEventNotifyControl::kContinue;
                // Our copy of an NPC someone else runs: the real one is in its owner's game, which sends
                // the hit itself (this one doubled every hit on a player standing in another's area).
                if (cause->GetFormID() != kPlayerRefId && IsMirroredNpc(cause->GetFormID())) return RE::BSEventNotifyControl::kContinue;
                CoopPlayerDamageMsg msg{};
                msg.targetPlayerId = pid;
                msg.damage = dmg;
                // Which NPC: the target only takes the hit if it can see that NPC (a player report: enemies
                // nobody could see kept hurting both players).
                msg.byNpc = cause->GetFormID() == kPlayerRefId ? 0u : std::max(cause->GetFormID(), kNpcCauseMin);
                Send(MessageType::CoopPlayerDamage, msg);
                g_stats.damageForwarded++;
                REX::INFO("[Coop] body of player {} hit by {:#x} for {:.1f}: forwarded", pid, cause->GetFormID(), dmg);
                return RE::BSEventNotifyControl::kContinue;
            }
        };

        ContainerSink g_containerSink;
        ActivateSink g_activateSink;
        HitSink g_hitSink;

        // Every FormID in a message is the sender's (or, where noted, a key that names the object in its
        // owner's game and is only compared, never looked up). Players with other mods or Creation Club
        // content number the same forms differently: rewrite them into ours (sync/LoadOrder).
        template <class T>
        T* Mut(CoopInboxItem& item)
        {
            return item.payload.size() >= sizeof(T) ? reinterpret_cast<T*>(item.payload.data()) : nullptr;
        }

        void TranslateInbound(CoopInboxItem& item, uint32_t sender)
        {
            auto tr = [sender](uint32_t& fid) { fid = LoadOrder::ToLocal(sender, fid); };
            auto mods = [&](CoopModEntry* m, uint8_t& n) {
                uint8_t kept = 0;
                for (uint8_t i = 0; i < std::min<uint8_t>(n, static_cast<uint8_t>(kMaxItemMods)); ++i) {
                    tr(m[i].modFormId);
                    if (m[i].modFormId) m[kept++] = m[i];
                }
                n = kept;
            };
            // Worn/held lists: items from a plugin we don't have are left out, not sent on as 0.
            auto forms = [&](uint32_t* f, uint8_t& n, size_t cap) {
                uint8_t kept = 0;
                for (uint8_t i = 0; i < std::min<size_t>(n, cap); ++i) {
                    tr(f[i]);
                    if (f[i]) f[kept++] = f[i];
                }
                n = kept;
            };
            switch (item.type) {
            case MessageType::CoopDynamicActor:
                if (auto* m = Mut<CoopDynamicActorMsg>(item)) {
                    tr(m->spawnFormId);
                    // hostRefId: a runtime ID (only a key), or the sender's companion, a placed reference that
                    // their NPC states name in our numbering too.
                    if (m->hostRefId < DynamicActors::kRuntimeIdStart) tr(m->hostRefId);
                }
                break;
            case MessageType::CoopAppearance: {
                // sync/Appearance.cpp Header v1: race @8, head part count @13, hair/beard colour and face
                // details @20/24/28, head parts after the 116-byte header.
                auto& b = item.payload;
                uint32_t version = 0;
                if (b.size() < 116 || (std::memcpy(&version, b.data() + 4, 4), version != 1)) break;
                auto at = [&](size_t off) { uint32_t v; std::memcpy(&v, b.data() + off, 4); tr(v); std::memcpy(b.data() + off, &v, 4); };
                at(8); at(20); at(24); at(28);
                const size_t parts = b[13];
                for (size_t i = 0; i < parts && 116 + i * 4 + 4 <= b.size(); ++i) at(116 + i * 4);
                break;
            }
            case MessageType::CoopEquipment:
                if (auto* m = Mut<CoopEquipmentMsg>(item)) {
                    forms(m->forms, m->count, std::size(m->forms));
                    tr(m->weaponFormId);
                    mods(m->weaponMods, m->numWeaponMods);
                    if (auto* pa = Mut<CoopArmoredEquipmentMsg>(item); pa && pa->tag == CoopArmoredEquipmentMsg::kTag)
                        tr(pa->preArmorTorso);
                }
                break;
            case MessageType::CoopNpcEquipment:
                if (auto* m = Mut<CoopNpcEquipmentMsg>(item)) {
                    tr(m->npcFormId);
                    forms(m->forms, m->count, std::size(m->forms));
                    tr(m->weaponFormId);
                    mods(m->weaponMods, m->numWeaponMods);
                }
                break;
            case MessageType::CoopNpcAnim:
                if (auto* m = Mut<CoopNpcAnimMsg>(item)) tr(m->npcFormId);
                break;
            case MessageType::CoopNpcSay:
                if (auto* m = Mut<CoopNpcSayMsg>(item)) { tr(m->npcFormId); tr(m->topicFormId); tr(m->infoFormId); }
                break;
            case MessageType::CoopNpcDamage:
                if (auto* m = Mut<CoopNpcDamageMsg>(item)) tr(m->npcFormId);   // the hitter's copy, by its own FormID
                break;
            case MessageType::CoopPlayerDamage:
                if (auto* m = Mut<CoopPlayerDamageMsg>(item); m && m->byNpc >= kNpcCauseMin) tr(m->byNpc);
                break;
            case MessageType::CoopWorldReq:
                if (auto* m = Mut<CoopWorldReqMsg>(item)) tr(m->space);
                break;
            case MessageType::CoopDoorStateReq:
                if (auto* m = Mut<CoopDoorStateReqMsg>(item))
                    for (uint32_t i = 0; i < std::min<uint32_t>(m->count, static_cast<uint32_t>(kMaxDoorsPerMsg)); ++i) tr(m->refs[i]);
                break;
            case MessageType::CoopDoorState:
                if (auto* m = Mut<CoopDoorStateMsg>(item))
                    for (uint32_t i = 0; i < std::min<uint32_t>(m->count, static_cast<uint32_t>(kMaxDoorsPerMsg)); ++i) tr(m->doors[i].refFormId);
                break;
            case MessageType::CoopRefsHidden:
                if (auto* m = Mut<CoopRefsHiddenMsg>(item))
                    for (uint32_t i = 0; i < std::min<uint32_t>(m->count, static_cast<uint32_t>(kMaxRefsPerMsg)); ++i) tr(m->refs[i]);
                break;
            case MessageType::CoopExplosion:
                if (auto* m = Mut<CoopExplosionMsg>(item)) { tr(m->explosionFormId); tr(m->space); }
                break;
            case MessageType::CoopContainerChange:
                if (auto* m = Mut<CoopContainerChangeMsg>(item)) { tr(m->containerFormId); tr(m->itemFormId); mods(m->mods, m->numMods); }
                break;
            case MessageType::CoopItemDropped:   // refFormId: the drop's key in the dropper's game
                if (auto* m = Mut<CoopItemDroppedMsg>(item)) { tr(m->itemFormId); tr(m->space); mods(m->mods, m->numMods); }
                break;
            case MessageType::CoopBuildPlaced:   // refFormId: the build's key in the builder's game
                if (auto* m = Mut<CoopBuildPlacedMsg>(item)) { tr(m->baseFormId); tr(m->workshopFormId); }
                break;
            case MessageType::CoopWirePlaced:   // wireRefFormId: the wire's key in the builder's game
                if (auto* m = Mut<CoopWirePlacedMsg>(item)) {
                    tr(m->baseFormId);
                    if (m->aOwner == 0) tr(m->aRef);
                    if (m->bOwner == 0) tr(m->bRef);
                }
                break;
            case MessageType::CoopVoice:
                if (auto* m = Mut<CoopVoiceMsg>(item)) tr(m->space);
                break;
            case MessageType::CoopWorkerAssigned:
                if (auto* m = Mut<CoopWorkerAssignedMsg>(item)) {
                    if (m->objOwner == 0) tr(m->objRef);
                    tr(m->npcFormId);
                }
                break;
            case MessageType::CoopRefActivated:
                if (auto* m = Mut<CoopRefActivatedMsg>(item); m && m->ownerId == 0) tr(m->ownerRefFormId);   // a plugin reference
                break;
            case MessageType::CoopFurniture:
                if (auto* m = Mut<CoopSeatMsg>(item); m && m->ownerId == 0) tr(m->ownerRefFormId);
                break;
            case MessageType::CoopNpcActivity:
                if (auto* m = Mut<CoopNpcActivityMsg>(item)) {
                    tr(m->npcFormId);
                    if (m->seatOwnerId == 0) tr(m->seatRefFormId);
                    tr(m->idleFormId);
                }
                break;
            case MessageType::CoopPowerArmor:
                if (auto* m = Mut<CoopPowerArmorMsg>(item))
                    for (uint8_t i = 0; i < std::min<uint8_t>(m->count, static_cast<uint8_t>(std::size(m->pieces))); ++i) tr(m->pieces[i]);
                break;
            case MessageType::CoopPropMoved:
                if (auto* m = Mut<CoopPropMovedMsg>(item)) tr(m->refFormId);
                break;
            case MessageType::CoopWorldRefTaken:
                if (auto* m = Mut<CoopWorldRefTakenMsg>(item)) tr(m->refFormId);
                break;
            case MessageType::CoopContainerSnapshotReq:
                if (auto* m = Mut<CoopContainerSnapshotReqMsg>(item)) tr(m->containerFormId);
                break;
            case MessageType::CoopContainerSnapshot:
                if (auto* m = Mut<CoopContainerSnapshotMsg>(item)) {
                    tr(m->containerFormId);
                    for (uint16_t i = 0; i < std::min<uint16_t>(m->count, static_cast<uint16_t>(std::size(m->entries))); ++i) tr(m->entries[i].itemFormId);
                }
                break;
            case MessageType::CoopQuestStage:
                if (auto* m = Mut<CoopQuestStageMsg>(item)) tr(m->questFormId);
                break;
            case MessageType::CoopLockChanged:
                if (auto* m = Mut<CoopLockChangedMsg>(item)) tr(m->refFormId);
                break;
            case MessageType::CoopWorldTime:
                if (auto* m = Mut<CoopWorldTimeMsg>(item)) tr(m->weatherFormId);
                break;
            default:
                break;   // no FormIDs, or only keys (drop taken, build moved/removed)
            }
        }

        void DispatchOne(const CoopInboxItem& item);

        // Messages come from another game, or from anyone who reached the server: numbers that would
        // put a copy outside the world, NaN damage or health, absurd item counts and unterminated
        // names are dropped (or fixed) here, before any of it reaches the game.
        bool Sanitize(CoopInboxItem& item)
        {
            auto fin = [](float v) { return std::isfinite(v); };
            auto pos = [](float x, float y, float z) { return SanePosition(x, y, z); };
            auto angles = [&](float a, float b, float c) { return fin(a) && fin(b) && fin(c); };
            auto damage = [&](float d) { return fin(d) && d >= 0.0f && d < 1.0e6f; };
            constexpr int32_t kMaxCount = 1000000;
            switch (item.type) {
            case MessageType::CoopPlayerDamage:
                if (auto* m = Mut<CoopPlayerDamageMsg>(item)) return damage(m->damage);
                break;
            case MessageType::CoopNpcDamage:
                if (auto* m = Mut<CoopNpcDamageMsg>(item)) return damage(m->damage);
                break;
            case MessageType::CoopContainerChange:
                if (auto* m = Mut<CoopContainerChangeMsg>(item)) return m->count >= -kMaxCount && m->count <= kMaxCount;
                break;
            case MessageType::CoopItemDropped:
                if (auto* m = Mut<CoopItemDroppedMsg>(item)) return m->count > 0 && m->count <= kMaxCount && pos(m->x, m->y, m->z);
                break;
            case MessageType::CoopExplosion:
                if (auto* m = Mut<CoopExplosionMsg>(item)) return pos(m->x, m->y, m->z);
                break;
            case MessageType::CoopWirePlaced:
                if (auto* m = Mut<CoopWirePlacedMsg>(item))
                    return pos(m->x, m->y, m->z) && angles(m->hx, m->hy, m->hz) && std::fabs(m->hx) < 1.0e5f && std::fabs(m->hy) < 1.0e5f &&
                           std::fabs(m->hz) < 1.0e5f && fin(m->slack) && fin(m->thickness);
                break;
            case MessageType::CoopWorldReq:
                if (auto* m = Mut<CoopWorldReqMsg>(item)) return pos(m->x, m->y, m->z);
                break;
            case MessageType::CoopWorldSnapshot:
                if (auto* m = Mut<CoopWorldSnapshotMsg>(item)) return pos(m->x, m->y, m->z) && fin(m->radius);
                break;
            case MessageType::CoopBuildPlaced:
                if (auto* m = Mut<CoopBuildPlacedMsg>(item)) return pos(m->x, m->y, m->z) && angles(m->ax, m->ay, m->az);
                break;
            case MessageType::CoopBuildMoved:
                if (auto* m = Mut<CoopBuildMovedMsg>(item)) return pos(m->x, m->y, m->z) && angles(m->ax, m->ay, m->az);
                break;
            case MessageType::CoopPropMoved:
                if (auto* m = Mut<CoopPropMovedMsg>(item)) return pos(m->x, m->y, m->z) && angles(m->ax, m->ay, m->az);
                break;
            case MessageType::CoopDynamicActor:
                if (auto* m = Mut<CoopDynamicActorMsg>(item)) return pos(m->x, m->y, m->z) && fin(m->angleZ);
                break;
            case MessageType::CoopPlayerVitals:
                if (auto* m = Mut<CoopPlayerVitalsMsg>(item)) return fin(m->health) && fin(m->maxHealth);
                break;
            case MessageType::CoopWorldTime:
                if (auto* m = Mut<CoopWorldTimeMsg>(item))
                    return fin(m->gameHour) && m->gameHour >= 0.0f && m->gameHour <= 24.0f && fin(m->gameDay) &&
                           fin(m->gameMonth) && fin(m->gameYear) && fin(m->timeScale) && m->timeScale >= 0.0f && m->timeScale <= 10000.0f;
                break;
            case MessageType::CoopHello:
                if (auto* m = Mut<CoopHelloMsg>(item)) return fin(m->loadedRadius);
                break;
            case MessageType::CoopAnimEvent:
                if (auto* m = Mut<CoopAnimEventMsg>(item)) m->name[sizeof(m->name) - 1] = '\0';
                break;
            case MessageType::CoopNpcAnim:
                if (auto* m = Mut<CoopNpcAnimMsg>(item)) m->name[sizeof(m->name) - 1] = '\0';
                break;
            default:
                break;
            }
            return true;
        }

        // Loading can keep the connection alive. The network inbox can still
        // contain edits to the previous save after the local queues were reset.
        // Leave hello, load order, world requests and unrelated traffic alone.
        bool StaleReferenceMessage(MessageType type, Clock::time_point receivedAt)
        {
            if (receivedAt >= g_referencesSince) return false;
            switch (type) {
            case MessageType::CoopQuestStage:
            case MessageType::CoopQuestSnapshotReq:
            case MessageType::CoopDynamicActor:
            case MessageType::CoopContainerSnapshotReq:
            case MessageType::CoopContainerSnapshot:
            case MessageType::CoopContainerChange:
            case MessageType::CoopItemDropped:
            case MessageType::CoopDropTaken:
            case MessageType::CoopWorldSnapshot:
            case MessageType::CoopRefsHidden:
            case MessageType::CoopBuildPlaced:
            case MessageType::CoopBuildMoved:
            case MessageType::CoopBuildRemoved:
            case MessageType::CoopWirePlaced:
            case MessageType::CoopWireRemoved:
            case MessageType::CoopWorkerAssigned:
            case MessageType::CoopRefActivated:
            case MessageType::CoopPropMoved:
            case MessageType::CoopFurniture:
            case MessageType::CoopNpcActivity:
            case MessageType::CoopPowerArmor:
            case MessageType::CoopEquipment:
            case MessageType::CoopNpcEquipment:
                return true;
            default:
                return false;
            }
        }

        void Dispatch(CoopInboxItem& item)
        {
            if (StaleReferenceMessage(item.type, item.receivedAt)) return;
            if (!Sanitize(item)) {
                static uint32_t s_dropped = 0;
                if (++s_dropped <= 20 || s_dropped % 1000 == 0)
                    REX::WARN("[Coop] dropped a malformed message (type {}, {} bytes) - {} so far",
                        static_cast<int>(item.type), item.payload.size(), s_dropped);
                return;
            }
            const uint32_t sender = item.payload.size() >= 4 ? *reinterpret_cast<const uint32_t*>(item.payload.data()) : 0;
            if (item.type == MessageType::CoopHello || item.type == MessageType::CoopPluginList ||
                !LoadOrder::Known(sender) || LoadOrder::Identical(sender)) {
                DispatchOne(item);
                return;
            }
            CoopInboxItem copy = item;
            TranslateInbound(copy, sender);
            if (item.type == MessageType::CoopEquipment) {
                // A load-order translation that dropped every form is not a request to strip the body.
                const auto* before = As<CoopEquipmentMsg>(item);
                const auto* after = As<CoopEquipmentMsg>(copy);
                if (before && after && before->count && !after->count) return;
            }
            DispatchOne(copy);
        }

        void DispatchOne(const CoopInboxItem& item)
        {
            if (item.type == MessageType::CoopHello) {
                if (auto* m = As<CoopHelloMsg>(item)) OnHello(*m);
                return;
            }
            const uint32_t sender = item.payload.size() >= 4 ? *reinterpret_cast<const uint32_t*>(item.payload.data()) : 0;
            if (item.type == MessageType::CoopPluginList) {
                OnPluginList(sender, item.payload);
                return;
            }
            if (item.type != MessageType::CoopPlayerDamage && item.type != MessageType::CoopPlayerVitals &&
                !FormIdSyncAllowed(sender)) return;

            // Attack/reload replays that waited out a loading screen (25 of one raider's at once
            // right after an interior load) would all play now: shots nobody fired. Only fresh ones.
            if (item.type == MessageType::CoopNpcAnim || item.type == MessageType::CoopAnimEvent) {
                const auto now = Clock::now();
                const int64_t nowMs = std::chrono::duration_cast<std::chrono::milliseconds>(now.time_since_epoch()).count();
                if (now - item.receivedAt > std::chrono::milliseconds(1500) || nowMs - g_loadedAtMs.load() < 2000) {
                    static int s_stale = 0;
                    if (s_stale++ < 10) REX::INFO("[Coop] stale combat animation dropped (waited {} ms)",
                        std::chrono::duration_cast<std::chrono::milliseconds>(now - item.receivedAt).count());
                    return;
                }
            }
            switch (item.type) {
            case MessageType::CoopDynamicActor:
                if (auto* m = As<CoopDynamicActorMsg>(item); m && m->senderId != Authority::MyId() && m->hostRefId && m->spawnFormId)
                    DynamicActors::OnAnnounce(m->senderId, m->hostRefId, m->spawnFormId, m->x, m->y, m->z, m->angleZ);
                break;
            case MessageType::CoopAppearance:
                Appearance::OnReceived(sender, item.payload.data(), item.payload.size());
                break;
            case MessageType::CoopEquipment:
                if (auto* m = As<CoopEquipmentMsg>(item); m && g_settings.equipment) {
                    const uint8_t n = std::min<uint8_t>(m->count, static_cast<uint8_t>(std::size(m->forms)));
                    if (Clock::now() - item.receivedAt > kOutfitPeriod + kOutfitGrace) break;
                    auto& want = g_wantEquip[m->senderId];
                    auto& wm = g_wantMods[m->senderId];
                    const auto* pa = As<CoopArmoredEquipmentMsg>(item);
                    const bool inFrame = pa && pa->tag == CoopArmoredEquipmentMsg::kTag;
                    wm.preArmorTorso = inFrame ? pa->preArmorTorso : 0;
                    if (wm.preArmorTorso >= 0x01000000 && !LoadOrder::Known(m->senderId)) wm.preArmorTorso = 0;
                    // A fresh armored save may replace an earlier one without a disconnect.
                    // Never fill a new sender's unknown outfit from that older save.
                    if (inFrame && !wm.preArmorTorso) g_outfitHints[m->senderId].torso = 0;
                    wm.explicitlyEmpty = !inFrame && !m->count && !m->weaponFormId && !m->numWeaponMods;
                    wm.receivedAt = item.receivedAt;
                    const auto oldForms = want;
                    const auto oldKey = ModKey(wm.weapon, wm.mods, wm.count);
                    want.assign(m->forms, m->forms + n);
                    std::sort(want.begin(), want.end());  // translation can change plugin order
                    wm.displayTorso = 0;
                    wm.hasPowerArmor = std::erase_if(want, [](uint32_t f) {
                        return IsPowerArmorItem(LookupForm<RE::TESForm>(f));
                    }) != 0 || inFrame;
                    ResolvePlayerOutfit(m->senderId, want, wm);
                    wm.weapon = m->weaponFormId;
                    wm.count = std::min<uint8_t>(m->numWeaponMods, static_cast<uint8_t>(kMaxItemMods));
                    std::copy_n(m->weaponMods, wm.count, wm.mods);
                    if (want != oldForms || ModKey(wm.weapon, wm.mods, wm.count) != oldKey) g_wantChangedAt[m->senderId] = Clock::now();
                }
                break;
            case MessageType::CoopPlayerDamage:
                if (auto* m = As<CoopPlayerDamageMsg>(item); m && g_settings.combat) OnPlayerDamage(*m);
                break;
            case MessageType::CoopWorldReq:
                if (auto* m = As<CoopWorldReqMsg>(item); m && g_settings.building) Workshop::OnWorldReq(*m);
                break;
            case MessageType::CoopWorldSnapshot:
                if (auto* m = As<CoopWorldSnapshotMsg>(item); m && g_settings.building) Workshop::OnWorldSnapshot(*m);
                break;
            case MessageType::CoopNpcEquipment:
                if (auto* m = As<CoopNpcEquipmentMsg>(item); m && g_settings.equipment && m->senderId != Authority::MyId()) OnNpcEquipment(*m, item.receivedAt);
                break;
            case MessageType::CoopNpcAnim:
                if (auto* m = As<CoopNpcAnimMsg>(item); m && g_settings.combatAnims) OnNpcAnim(*m);
                break;
            case MessageType::CoopNpcSay:
                if (auto* m = As<CoopNpcSayMsg>(item)) Dialogue::OnSay(*m);
                break;
            case MessageType::CoopFurniture:
                if (auto* m = As<CoopSeatMsg>(item)) Workshop::OnFurniture(*m);
                break;
            case MessageType::CoopNpcActivity:
                if (auto* m = As<CoopNpcActivityMsg>(item); m && g_settings.combatAnims) Activity::OnNpcActivity(*m);
                break;
            case MessageType::CoopPowerArmor:
                if (auto* m = As<CoopPowerArmorMsg>(item); m && g_settings.equipment && m->senderId != Authority::MyId()) {
                    Activity::OnPowerArmor(*m);
                    ObservePlayerArmor(m->senderId, m->inArmor != 0, item.receivedAt);
                }
                break;
            case MessageType::CoopRefsHidden:
                if (auto* m = As<CoopRefsHiddenMsg>(item); m && g_settings.building) Workshop::OnRefsHidden(*m);
                break;
            case MessageType::CoopExplosion:
                if (auto* m = As<CoopExplosionMsg>(item); m && g_settings.combat) Explosions::OnReceived(*m, item.receivedAt);
                break;
            case MessageType::CoopNpcDamage:
                if (auto* m = As<CoopNpcDamageMsg>(item); m && g_settings.combat) OnNpcDamage(*m);
                break;
            case MessageType::CoopContainerChange:
                if (g_settings.items) ReceiveContainerChange(item);
                break;
            case MessageType::CoopItemDropped:
                if (auto* m = As<CoopItemDroppedMsg>(item); m && g_settings.items) OnItemDropped(*m, item.receivedAt);
                break;
            case MessageType::CoopDropTaken:
                if (auto* m = As<CoopDropTakenMsg>(item); m && g_settings.items) OnDropTaken(*m);
                break;
            case MessageType::CoopBuildPlaced:
                if (auto* m = As<CoopBuildPlacedMsg>(item); m && g_settings.building) Workshop::OnPlaced(*m);
                break;
            case MessageType::CoopWirePlaced:
                if (auto* m = As<CoopWirePlacedMsg>(item); m && g_settings.building) Workshop::OnWirePlaced(*m);
                break;
            case MessageType::CoopVoice:
                Voice::OnPacket(item.payload);
                break;
            case MessageType::CoopWireRemoved:
                if (auto* m = As<CoopWireRemovedMsg>(item); m && g_settings.building) Workshop::OnWireRemoved(*m);
                break;
            case MessageType::CoopWorkerAssigned:
                if (auto* m = As<CoopWorkerAssignedMsg>(item); m && g_settings.building) Workshop::OnWorkerAssigned(*m);
                break;
            case MessageType::CoopBuildMoved:
                if (auto* m = As<CoopBuildMovedMsg>(item); m && g_settings.building) Workshop::OnMoved(*m);
                break;
            case MessageType::CoopBuildRemoved:
                if (auto* m = As<CoopBuildRemovedMsg>(item); m && g_settings.building) Workshop::OnRemoved(*m);
                break;
            case MessageType::CoopRefActivated:
                if (auto* m = As<CoopRefActivatedMsg>(item); m && g_settings.building) Workshop::OnActivated(*m);
                break;
            case MessageType::CoopPlayerVitals:
                if (auto* m = As<CoopPlayerVitalsMsg>(item)) {
                    std::lock_guard lk(g_vitalsMutex);
                    g_vitals[m->senderId] = { m->health, m->maxHealth, m->dead != 0 };
                }
                break;
            case MessageType::CoopPropMoved:
                if (auto* m = As<CoopPropMovedMsg>(item); m && g_settings.building) Workshop::OnPropMoved(*m);
                break;
            case MessageType::CoopWorldRefTaken:
                if (auto* m = As<CoopWorldRefTakenMsg>(item); m && g_settings.items) OnWorldRefTaken(*m);
                break;
            case MessageType::CoopContainerSnapshotReq:
                if (auto* m = As<CoopContainerSnapshotReqMsg>(item); m && g_settings.items) OnSnapshotRequest(*m);
                break;
            case MessageType::CoopContainerSnapshot:
                if (auto* m = As<CoopContainerSnapshotMsg>(item); m && g_settings.items) OnSnapshot(*m);
                break;
            case MessageType::CoopQuestStage:
                if (auto* m = As<CoopQuestStageMsg>(item); m && g_settings.quests) OnQuestStage(*m, item.receivedAt);
                break;
            case MessageType::CoopQuestSnapshotReq:
                if (g_settings.quests) OnQuestSnapshotRequest();
                break;
            case MessageType::CoopAnimEvent:
                if (auto* m = As<CoopAnimEventMsg>(item); m && g_settings.combatAnims) OnAnimEvent(*m);
                break;
            case MessageType::CoopLockChanged:
                if (auto* m = As<CoopLockChangedMsg>(item); m && g_settings.items) OnLockChanged(*m);
                break;
            case MessageType::CoopDowned:
                if (auto* m = As<CoopDownedMsg>(item)) Downed::OnDowned(*m);
                break;
            case MessageType::CoopRevive:
                if (auto* m = As<CoopReviveMsg>(item)) Downed::OnRevive(*m);
                break;
            case MessageType::WarsPlayerCamp:
                if (auto* m = As<WarsPlayerCampMsg>(item)) Wars::MyCamp::OnRemote(*m);
                break;
            case MessageType::CoopDoorStateReq:
                if (auto* m = As<CoopDoorStateReqMsg>(item); m && g_settings.building) OnDoorStateReq(*m);
                break;
            case MessageType::CoopDoorState:
                if (auto* m = As<CoopDoorStateMsg>(item); m && g_settings.building) OnDoorState(*m);
                break;
            case MessageType::CoopWorldTime:
                if (auto* m = As<CoopWorldTimeMsg>(item); m && g_settings.worldTime) OnWorldTime(*m);
                break;
            case MessageType::WarsSquadOnline:
            case MessageType::WarsSquadOffline:
            case MessageType::WarsSquadGoal:
            case MessageType::WarsChatter:
                Wars::Squads::OnMessage(static_cast<uint16_t>(item.type), item.payload);   // only acts in a Wars world
                break;
            case MessageType::WarsCamp:
            case MessageType::WarsCampGone:
                Wars::Camps::OnMessage(static_cast<uint16_t>(item.type), item.payload);
                break;
            case MessageType::WarsCapture:
            case MessageType::WarsClaim:
                Wars::Claims::OnMessage(static_cast<uint16_t>(item.type), item.payload);
                break;
            case MessageType::WarsTeamInfo:
            case MessageType::WarsCrew:
            case MessageType::WarsNotice:
                Wars::Teams::OnMessage(static_cast<uint16_t>(item.type), item.payload);
                break;
            case MessageType::WarsVoice:
                Wars::Voice::OnPacket(item.payload);
                break;
            default:
                break;
            }
        }
    }

    Settings& GetSettings() { return g_settings; }
    bool IsLoadOrderMismatch() { return g_hostMismatch && !LoadOrder::Known(Authority::HostId()); }
    size_t MismatchedPlayers() { return g_badSenders.size(); }
    const Stats& GetStats() { return g_stats; }

    void InstallHooks()
    {
        std::size_t found = 0;
        const auto n = HookAllCalls(g_setStage.address(), SetStageHook, 64, &found);
        REX::INFO("[Coop] quest stages hooked at {} of {} call site(s)", n, found);
    }

    void RegisterSinks()
    {
        if (auto* src = RE::TESContainerChangedEvent::GetEventSource()) src->RegisterSink(&g_containerSink);
        if (auto* src = RE::TESActivateEvent::GetEventSource()) src->RegisterSink(&g_activateSink);
        auto* hitSrc = RE::TESHitEvent::GetEventSource();
        if (hitSrc) hitSrc->RegisterSink(&g_hitSink);
        REX::INFO("[Coop] event sinks registered (container, activate, hit {})", static_cast<void*>(hitSrc));
    }

    bool SyncTimeWithHost()
    {
        if (IsHost() || g_hostTimeAt == Clock::time_point{}) return false;
        // The host's clock moved on since that message: by the game time those real seconds are worth.
        CoopWorldTimeMsg m = g_hostTime;
        const float secs = std::chrono::duration<float>(Clock::now() - g_hostTimeAt).count();
        m.gameHour += secs * m.timeScale / 3600.0f;
        if (m.gameHour >= 24.0f) m.gameHour -= 24.0f;   // the date follows with the host's next message
        ApplyWorldTime(m, true);
        REX::INFO("[Coop] time synced with the host by hand: {:.2f}h", m.gameHour);
        return true;
    }

    // A part of the tick that took over 2 ms (a hitch you can feel at 60 FPS) is named in the log, 40 times at most.
    struct SlowWatch {
        const char* part;
        std::chrono::steady_clock::time_point t0 = std::chrono::steady_clock::now();
        explicit SlowWatch(const char* a_part) : part(a_part) {}
        ~SlowWatch()
        {
            static int s_lines = 0;
            if (s_lines >= 40) return;
            const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
            if (ms > 2.0) { ++s_lines; REX::INFO("[Perf] slow tick part: {} {:.1f} ms", part, ms); }
        }
    };

    static void ResetBodyEquipment();

    void Tick()
    {
        auto& net = NetworkClient::GetInstance();
        const auto session = net.ActiveSession();
        if (!session) return;
        if (g_outfitSession && g_outfitSession != session) {
            ResetBodyEquipment();
            ResetDrops();
            g_helloSent = false;  // reconnect before the offline tick: ask the new host again
        }
        g_outfitSession = session;
        CalmBodyHitNpcs();

        if (!g_helloSent) {
            g_helloSent = true;
            SendHello(false);
            SendPluginList();
        }
        // Our own character, on connect and every 10 s (late joiners; receivers ignore repeats).
        static Clock::time_point s_lastLook{}, s_lastRead{};
        static std::vector<uint8_t> s_look;
        if (Clock::now() - s_lastLook >= std::chrono::seconds(10)) {
            SlowWatch w("appearance");
            s_lastLook = Clock::now();
            if (s_look.empty() || Appearance::TakeLookDirty() || s_lastLook - s_lastRead >= std::chrono::seconds(60)) {
                s_look = Appearance::LookToSend();   // saved "co-op look" if any, else this character
                s_lastRead = s_lastLook;
            }
            const auto& blob = s_look;
            if (!blob.empty()) {
                net.SendPacket(MessageType::CoopAppearance, blob.data(), static_cast<uint32_t>(blob.size()));
                g_stats.sent++;
                static bool s_dumped = false;   // debugging/test aid ([Debug] BodyTrace): the exact bytes we send
                if (!s_dumped && g_settings.hitTrace) {
                    s_dumped = true;
                    if (FILE* f = std::fopen("Data/F4SE/Plugins/F4MP_appearance.bin", "wb")) {
                        std::fwrite(blob.data(), 1, blob.size(), f);
                        std::fclose(f);
                    }
                    REX::INFO("[Appearance] local appearance captured ({} bytes)", blob.size());
                }
            }
        }
        Authority::Refresh();
        RefreshQuestContext();
        { SlowWatch w("inbox"); for (auto& item : net.DrainCoopInbox()) Dispatch(item); }
        SendOwnVitals();   // health on name tags works whatever the plugin lists
        if (IsLoadOrderMismatch()) {
            ClearPendingDrops();
            g_incomingDrops.clear();
            // A reconnect may pause world sync, but never the running campaign rescue clock.
            if (Downed::IsDown() && !Wars::Mode()) Downed::Tick();
            return;
        }
        if (g_settings.building) { SlowWatch w("workshop"); Workshop::Tick(); }

        if (g_settings.equipment) {
            SlowWatch w("equipment");
            PollLocalEquipment();
            ApplyEquipmentToBodies();
            SendNpcEquipment();
            ApplyNpcEquipment();
        }
        // A body is only ever hit by NPCs running on our game (mirrored ones have their AI off),
        // so every game forwards hits on bodies to their players.
        for (auto& [pid, bodyId] : GetBodies()) {
            auto* body = LookupForm<RE::Actor>(bodyId);
            HideGoreCaps(body);
            WatchBodyVisibility(pid, body);
        }
        if (g_settings.combat) {
            WatchBodyDamage();
            Explosions::Tick();
        } else {
            Explosions::Reset();
        }
        { SlowWatch w("dynamic actors"); DynamicActors::ClientTick(); }
        { SlowWatch w("activity"); Activity::Tick(); }
        { SlowWatch w("dialogue"); Dialogue::Tick(); }
        Downed::Tick();

        const auto now = Clock::now();
        if (g_settings.quests && now - g_lastQuestPoll >= std::chrono::milliseconds(500)) {
            g_lastQuestPoll = now;
            SlowWatch w("quests");
            CheckAppliedQuests();
            PollQuests();
        }
        if (g_settings.quests) {
            DrainStagesSet();
            DrainQuestBacklog();
            DrainSnapshotOut();
        }

        if (g_settings.items && !g_hostMismatch) {
            CheckPendingDrops(session);
            PlaceNearbyDrops(session);
        } else {
            ClearPendingDrops();
            g_incomingDrops.clear();
        }
        if (g_settings.items) PollLocks();
        if (g_settings.building) AskDoorStates();
        SendCombatEvents();
        RetryAnimEvents();
        GraphOverride::CaptureNpcEvents(g_settings.combatAnims);
        SendNpcCombatEvents();

        SyncPausesAndWaits();
        const auto peers = net.GetRemotePlayers();
        PruneOutfitHints(peers);
        WorldPause::SetRealTimeVats(g_settings.realTimeVats && !peers.empty());
        static Clock::time_point s_lastTime{};
        if (IsHost() && g_settings.worldTime && now - s_lastTime >= std::chrono::seconds(2)) {
            s_lastTime = now;
            SendWorldTime();
        }
    }

    static void ResetBodyEquipment()
    {
        g_outfitSession = 0;
        g_localOutfit = {};
        g_outfitHints.clear();
        g_joinOutfitRetry = {};
        g_lastEquipSend = {};
        g_lastSentEquip.clear();
        g_lastSentMods.clear();
        g_wantEquip.clear();
        g_wantMods.clear();
        g_appliedEquip.clear();
        g_bodyVis.clear();
        g_appliedMods.clear();
        g_wantChangedAt.clear();
        g_equipAppliedAt.clear();
        g_equipVerify.clear();
        g_periodicFixes.clear();
        g_bodyGoreChecked.clear();
    }

    void OnGameLoaded()
    {
        ResetQuestSync();
        ResetDrops();
        ResetBodyEquipment();
        ResetReferenceCaches();
        g_pendingSnapshot.clear();
        g_reportedStacks.clear();
        Explosions::Reset();
        Activity::OnGameLoaded();
        NpcLife::Clear(true);
        DynamicActors::OnGameLoaded();
        g_npcOwners.clear();
        g_ourHitAt.clear();
        g_deathReported.clear();
        Downed::Reset();   // a down state never carries into another save
        g_loadedAtMs = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now().time_since_epoch()).count();
    }

    void OnDisconnected()
    {
        ResetDrops();
        LoadOrder::Reset();
        WorldPause::SetRealTimeVats(false);   // single player again: VATS as the game made it
        ResetBodyEquipment();
        ResetReferenceCaches();
        g_reportedStacks.clear();
        g_animRetry.clear();
        NpcLife::Clear(false);
        GraphOverride::ClearMirrors();
        DynamicActors::Reset();
        Workshop::Reset();
        Activity::Reset();
        Authority::Reset();
        g_npcOwners.clear();
        g_ourHitAt.clear();
        g_deathReported.clear();
        Explosions::Reset();
        Dialogue::Reset();   // the player's own subtitle settings back
        Downed::OnDisconnected();
        Wars::MyCamp::Reset();
        g_pendingSnapshot.clear();
        ResetQuestSync();
        g_doorMismatch.clear();
        g_doorsUsed.clear();
        g_lockWatch.clear();
        g_helloSent = false;
        g_hostMismatch = false;
        g_badSenders.clear();
        NetworkClient::GetInstance().DrainCoopInbox();
    }

    bool GetPlayerVitals(uint32_t playerId, float& health, float& maxHealth, bool& dead)
    {
        std::lock_guard lk(g_vitalsMutex);
        auto it = g_vitals.find(playerId);
        if (it == g_vitals.end()) return false;
        health = it->second.health;
        maxHealth = it->second.maxHealth;
        dead = it->second.dead;
        return true;
    }

    float GetHealth(RE::Actor* actor)
    {
        auto* hp = HealthAV();
        return actor && hp ? actor->GetActorValue(*hp) : 0.0f;
    }

    static bool WaitForFirstOutfit(bool enabled, bool received, bool applied, Clock::duration age)
    {
        // Allow one periodic snapshot from an older sender and a bounded application grace.
        return enabled && !(received && applied) && age < kOutfitPeriod + kOutfitGrace;
    }

    // Runs in the body tick too, even when a mod mismatch skips the equipment tick.
    void UpdateBodyReveal(uint32_t pid, RE::Actor* body, bool newlyBound)
    {
        if (!body) return;
        const auto id = body->GetFormID();
        auto& v = g_bodyVis[id];
        if (newlyBound) {
            v = {};
            v.waitingForOutfit = true;
            // A new reference can reuse an old body's ID. Discard its local checks, not a
            // recent player snapshot that may already have arrived before the actor was bound.
            g_appliedEquip.erase(id);
            g_appliedMods.erase(id);
            g_equipAppliedAt.erase(id);
            g_equipVerify.erase(id);
            g_periodicFixes.erase(id);
            g_bodyGoreChecked.erase(id);
            const auto snapshot = g_wantMods.find(pid);
            if (snapshot != g_wantMods.end() && Clock::now() - snapshot->second.receivedAt > kOutfitPeriod + kOutfitGrace) {
                g_wantMods.erase(snapshot);
                g_wantEquip.erase(pid);
                g_wantChangedAt.erase(pid);
            }
        }
        if (!v.waitingForOutfit) return;
        auto* root = body->Get3D();
        if (!root) return;
        const auto now = Clock::now();
        if (v.shownAt == Clock::time_point{}) v.shownAt = now;
        const auto age = now - v.shownAt;
        const bool received = g_wantEquip.contains(pid);
        const bool applied = received && !v.pendingClothing && EquipmentSettled(pid, id);
        v.waitingForOutfit = WaitForFirstOutfit(g_settings.equipment, received, applied, age);
        root->SetAppCulled(v.waitingForOutfit);
        if (v.waitingForOutfit) return;
        const char* reason = !g_settings.equipment ? "disabled" :
            !received ? "timeout-no-snapshot" : !applied ? "timeout-not-applied" :
            g_wantMods.at(pid).explicitlyEmpty ? "confirmed-empty" : "applied";
        REX::INFO("[Body] player {} actor {:#x} revealed after {} ms, equipment received {} applied {} reason {}",
            pid, id, std::chrono::duration_cast<std::chrono::milliseconds>(age).count(), received, applied, reason);
    }

    bool EquipmentSettled(uint32_t playerId, uint32_t bodyId)
    {
        auto want = g_wantEquip.find(playerId);
        if (want == g_wantEquip.end()) return true;   // nothing heard yet: the body keeps what it has
        auto applied = g_appliedEquip.find(bodyId);
        if (applied == g_appliedEquip.end() || applied->second != want->second) return false;
        const WantMods& wm = g_wantMods[playerId];
        auto mods = g_appliedMods.find(bodyId);
        return mods != g_appliedMods.end() && mods->second == ModKey(wm.weapon, wm.mods, wm.count);
    }

    bool TakeNpcRedraw(uint32_t localFormId)
    {
        auto it = g_npcRedrawAt.find(localFormId);
        if (it == g_npcRedrawAt.end() || Clock::now() < it->second) return false;
        g_npcRedrawAt.erase(it);
        auto owner = g_npcOwners.find(localFormId);
        auto* actor = LookupForm<RE::Actor>(localFormId);
        return actor && owner != g_npcOwners.end() && owner->second.handle.get().get() == actor;
    }

    void MarkOurHit(uint32_t localFormId) { g_ourHitAt[localFormId] = Clock::now(); }

    void ReleaseNpcMirror(uint32_t localFid)
    {
        ForgetNpcEquipment(localFid);
        g_npcOwners.erase(localFid);
        g_ourHitAt.erase(localFid);
        g_deathReported.erase(localFid);
    }

    void ApplyNpcHealth(RE::Actor* actor, uint32_t ownerId, uint32_t formId, float hostHealth)
    {
        auto* hp = HealthAV();
        if (!actor || !hp) return;
        const float cur = actor->GetActorValue(*hp);
        const uint32_t local = actor->GetFormID();

        TrackNpcOwner(actor, ownerId, formId);   // our hits on it go to the owner (HitSink)

        if (static_cast<RE::ACTOR_LIFE_STATE>(actor->lifeState) == RE::ACTOR_LIFE_STATE::kDead) {
            // Dead here, alive in its owner's game. Hits are forwarded one by one, but burning, poison and bleeding
            // aren't hits: a copy our flamer set on fire burned to death here while the real one took only the
            // flame's hits (dead on one screen, still alive and down on the other). If
            // our side was fighting it, the death is ours: the owner gets the rest of its health as a hit.
            auto hit = g_ourHitAt.find(local);
            if (hostHealth > 0.0f && hit != g_ourHitAt.end() && Clock::now() - hit->second < std::chrono::seconds(15)) {
                auto& [at, n] = g_deathReported[local];
                if (n < 3 && Clock::now() - at > std::chrono::seconds(2)) {
                    CoopNpcDamageMsg msg{};
                    msg.ownerId = ownerId;
                    msg.npcFormId = formId;
                    msg.damage = hostHealth + 50.0f;
                    Send(MessageType::CoopNpcDamage, msg);
                    at = Clock::now();
                    ++n;
                    REX::INFO("[Coop] NPC {:#x} died here but lives in player {}'s game ({:.1f} health): finishing blow sent ({} of 3)",
                        local, ownerId, hostHealth, n);
                }
            }
            return;
        }

        if (std::fabs(cur - hostHealth) > 0.5f)
            actor->ModActorValue(RE::ACTOR_VALUE_MODIFIER::kDamage, *hp, hostHealth - cur);
    }
}
