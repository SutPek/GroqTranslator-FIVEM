// Groq Translate Hook — BepInEx 6 (Unity IL2CPP) plugin.
//
// Replaces on-screen text at the source instead of OCR-ing it: a Harmony prefix
// on the TMP_Text / UI.Text `set_text` setter swaps the string on its way into
// the widget. Translation is served by translate_bridge.py on localhost, which
// owns the Groq key, batching, pacing and the SQLite cache.
//
// Flow per unique string:
//   1. first time seen  -> queue for translation, return the original text
//   2. bridge answers    -> cache[str] = translation
//   3. next set_text of the same string -> the translated string goes in
// Games re-apply text on every UI refresh, so step 3 usually happens within a
// frame or two. Nothing here blocks the render thread: HTTP happens on the
// thread pool.
//
// Requires: BepInEx 6 IL2CPP (BepInEx.Unity.IL2CPP), HarmonyX, the game's
// generated interop assemblies. Build inside the BepInEx 6 plugin template
// (dotnet new bepinex6-il2cpp -o GroqTranslate) and drop this file into it.
//
// NOTE: this file is not compiled in the repo that ships it (no BepInEx /
// Il2CppInterop reference assemblies present). The Python bridge it talks to is
// tested. Anti-cheat note: an injected plugin is visible to kernel anti-cheat.
// For EAC-protected titles use main.py (the external OCR overlay) instead.

using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using UnityEngine;

namespace GroqTranslate
{
    [BepInPlugin("com.operator.groqtranslate", "Groq Translate Hook", "1.0.0")]
    public class Plugin : BasePlugin
    {
        internal static ManualLogSource Logger;
        internal static ConfigEntry<bool> Enabled;
        internal static ConfigEntry<string> Endpoint;
        internal static ConfigEntry<string> TargetLanguage;
        internal static ConfigEntry<int> MaxInFlight;
        internal static ConfigEntry<int> MinCharacters;

        public override void Load()
        {
            Logger = Log;
            Enabled = Config.Bind("General", "Enabled", true, "Turn translation on/off without restarting.");
            Endpoint = Config.Bind("General", "Endpoint", "http://127.0.0.1:8765/translate", "Local translate_bridge.py route.");
            TargetLanguage = Config.Bind("General", "TargetLanguage", "Indonesian", "Target language passed to the bridge.");
            MaxInFlight = Config.Bind("General", "MaxInFlight", 2, "Concurrent bridge requests.");
            MinCharacters = Config.Bind("General", "MinCharacters", 2, "Skip shorter strings (numbers, icons, single keys).");

            var harmony = new Harmony("com.operator.groqtranslate");
            int patched = 0;
            try
            {
                harmony.PatchAll(typeof(TmpTextHook));
                patched++;
                Logger.LogInfo("TMP_Text.set_text hooked");
            }
            catch (Exception e)
            {
                Logger.LogWarning($"TMP_Text hook not applied: {e.Message}");
            }
            try
            {
                harmony.PatchAll(typeof(UguiTextHook));
                patched++;
                Logger.LogInfo("UI.Text.set_text hooked");
            }
            catch (Exception e)
            {
                Logger.LogWarning($"UI.Text hook not applied: {e.Message}");
            }
            Logger.LogInfo($"Groq Translate ready ({patched} hook(s)) -> {Endpoint.Value} [{TargetLanguage.Value}]");
        }
    }

    internal static class TextBridge
    {
        private static readonly HttpClient Http = new HttpClient { Timeout = TimeSpan.FromSeconds(15) };
        private static readonly ConcurrentDictionary<string, string> Translated = new ConcurrentDictionary<string, string>();
        private static readonly ConcurrentDictionary<string, byte> Wanted = new ConcurrentDictionary<string, byte>();
        private static readonly ConcurrentDictionary<string, byte> Outputs = new ConcurrentDictionary<string, byte>();
        private static readonly ConcurrentQueue<string> Queue = new ConcurrentQueue<string>();
        private static int _inFlight;

        public static string Translate(string value)
        {
            if (!Plugin.Enabled.Value || string.IsNullOrEmpty(value))
                return value;

            string text = value.Trim();
            if (text.Length < Plugin.MinCharacters.Value || !HasLetter(text))
                return value;

            // Our own output coming back through the setter: leave it alone.
            if (Outputs.ContainsKey(value))
                return value;

            if (Translated.TryGetValue(text, out var ready))
                return ready;

            if (Wanted.TryAdd(text, 0))
                Queue.Enqueue(text);
            Pump();
            return value;
        }

        private static bool HasLetter(string text)
        {
            foreach (char c in text)
                if (char.IsLetter(c))
                    return true;
            return false;
        }

        private static void Pump()
        {
            if (Volatile.Read(ref _inFlight) >= Math.Max(1, Plugin.MaxInFlight.Value))
                return;
            if (!Queue.TryDequeue(out string text))
                return;

            Interlocked.Increment(ref _inFlight);
            _ = Task.Run(async () =>
            {
                try
                {
                    string payload = JsonSerializer.Serialize(new
                    {
                        lines = new[] { text },
                        target = Plugin.TargetLanguage.Value,
                    });
                    using var body = new StringContent(payload, Encoding.UTF8, "application/json");
                    using var response = await Http.PostAsync(Plugin.Endpoint.Value, body).ConfigureAwait(false);
                    if (!response.IsSuccessStatusCode)
                    {
                        Plugin.Logger.LogWarning($"bridge returned {(int)response.StatusCode}");
                        return;
                    }
                    string json = await response.Content.ReadAsStringAsync().ConfigureAwait(false);
                    using var doc = JsonDocument.Parse(json);
                    if (doc.RootElement.TryGetProperty("translations", out var array) && array.GetArrayLength() > 0)
                    {
                        string translated = array[0].GetString();
                        if (!string.IsNullOrEmpty(translated) && translated != text)
                        {
                            Translated[text] = translated;
                            Outputs[translated] = 0;
                            Plugin.Logger.LogDebug($"{text}  =>  {translated}");
                        }
                    }
                }
                catch (Exception e)
                {
                    Plugin.Logger.LogDebug($"bridge call failed: {e.Message}");
                }
                finally
                {
                    Wanted.TryRemove(text, out _);
                    Interlocked.Decrement(ref _inFlight);
                    Pump();
                }
            });
        }
    }

    [HarmonyPatch(typeof(TMPro.TMP_Text), "set_text")]
    internal static class TmpTextHook
    {
        private static void Prefix(ref string value)
        {
            try
            {
                value = TextBridge.Translate(value);
            }
            catch (Exception e)
            {
                Plugin.Logger.LogDebug($"tmp hook: {e.Message}");
            }
        }
    }

    [HarmonyPatch(typeof(UnityEngine.UI.Text), "set_text")]
    internal static class UguiTextHook
    {
        private static void Prefix(ref string value)
        {
            try
            {
                value = TextBridge.Translate(value);
            }
            catch (Exception e)
            {
                Plugin.Logger.LogDebug($"ui hook: {e.Message}");
            }
        }
    }
}
