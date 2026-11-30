// Windows companion: no Python runtime, OCR, Steam configuration or game injection.
// Built with the Windows .NET Framework compiler, like the existing Steam helper.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace EldenTracker {
    public sealed class LaunchGate {
        public string Game { get; set; }
        public bool Handled { get; set; }
        public int Attempts { get; set; }
        public long RetryAfter { get; set; }

        // null means detection unavailable; empty means a confirmed absence.
        public bool ShouldLaunch(string game, bool trackerRunning, bool suppress, long now) {
            if (game == null) return false;
            if (game != Game) {
                Game = game; Handled = false; Attempts = 0; RetryAfter = 0;
            }
            if (game.Length == 0) return false;
            if (trackerRunning || suppress) Handled = true;
            return !Handled && Attempts < 3 && now >= RetryAfter;
        }
        public void Attempt(long now) { Attempts++; RetryAfter = now + TimeSpan.FromSeconds(30).Ticks; }
    }

    internal static class Native {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        internal struct ProcessEntry {
            internal uint Size, Usage, ProcessId;
            internal UIntPtr Heap;
            internal uint Module, Threads, Parent;
            internal int Priority;
            internal uint Flags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] internal string Name;
        }
        [DllImport("kernel32.dll", SetLastError = true)] internal static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint id);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] internal static extern bool Process32FirstW(IntPtr snapshot, ref ProcessEntry entry);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] internal static extern bool Process32NextW(IntPtr snapshot, ref ProcessEntry entry);
        [DllImport("kernel32.dll", SetLastError = true)] internal static extern bool ProcessIdToSessionId(uint id, out uint session);
        [DllImport("kernel32.dll", SetLastError = true)] internal static extern IntPtr OpenProcess(uint access, bool inherit, uint id);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] internal static extern bool QueryFullProcessImageNameW(IntPtr process, uint flags, StringBuilder path, ref uint size);
        [DllImport("kernel32.dll", SetLastError = true)] internal static extern bool GetProcessTimes(IntPtr process, out long created, out long exit, out long kernel, out long user);
        [DllImport("kernel32.dll")] internal static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] internal static extern int GetCurrentPackageFamilyName(ref uint length, StringBuilder name);

        internal static string PackageFamily() {
            uint length = 0;
            int result = GetCurrentPackageFamilyName(ref length, null);
            if (result == 15700) return null;
            if (result != 122 || length > 1024) throw new InvalidOperationException();
            StringBuilder name = new StringBuilder((int)length);
            if (GetCurrentPackageFamilyName(ref length, name) != 0) throw new InvalidOperationException();
            return name.ToString();
        }

        internal static string GameSession() {
            uint session;
            if (!ProcessIdToSessionId((uint)Process.GetCurrentProcess().Id, out session)) return null;
            IntPtr snapshot = CreateToolhelp32Snapshot(2, 0);
            if (snapshot == new IntPtr(-1)) return null;
            List<string> identities = new List<string>();
            bool unknown = false;
            try {
                ProcessEntry entry = new ProcessEntry();
                entry.Size = (uint)Marshal.SizeOf(typeof(ProcessEntry));
                if (!Process32FirstW(snapshot, ref entry)) return null;
                do {
                    if (!String.Equals(entry.Name, "eldenring.exe", StringComparison.OrdinalIgnoreCase)) continue;
                    uint ownerSession;
                    if (!ProcessIdToSessionId(entry.ProcessId, out ownerSession)) { unknown = true; continue; }
                    if (ownerSession != session) continue;
                    // Limited information only: neither read nor write the game's memory.
                    IntPtr process = OpenProcess(0x1000, false, entry.ProcessId);
                    if (process == IntPtr.Zero) { unknown = true; continue; }
                    try {
                        uint size = 32768;
                        StringBuilder path = new StringBuilder((int)size);
                        long created, exit, kernel, user;
                        if (!QueryFullProcessImageNameW(process, 0, path, ref size) ||
                            !GetProcessTimes(process, out created, out exit, out kernel, out user)) {
                            unknown = true; continue;
                        }
                        if (!String.Equals(Path.GetFileName(path.ToString()), "eldenring.exe", StringComparison.OrdinalIgnoreCase)) continue;
                        identities.Add(entry.ProcessId.ToString() + ":" + created.ToString());
                    } finally { CloseHandle(process); }
                } while (Process32NextW(snapshot, ref entry));
                if (Marshal.GetLastWin32Error() != 18) unknown = true;
            } finally { CloseHandle(snapshot); }
            if (unknown) return null;
            identities.Sort(StringComparer.Ordinal);
            return String.Join(";", identities.ToArray());
        }
    }

    [ComImport, Guid("2e941141-7f97-4756-ba1d-9decde894a3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IApplicationActivationManager {
        [PreserveSig] int ActivateApplication([MarshalAs(UnmanagedType.LPWStr)] string appId,
            [MarshalAs(UnmanagedType.LPWStr)] string arguments, uint options, out uint processId);
        [PreserveSig] int ActivateForFile(IntPtr appId, IntPtr items, IntPtr verb, out uint processId);
        [PreserveSig] int ActivateForProtocol(IntPtr appId, IntPtr items, out uint processId);
    }

    internal static class Program {
        internal const string TrackerInstance = @"Local\EldenRingPvPTracker.Instance.v1";
        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
        private static string stateDirectory, scope, family, root;

        private static string Name(string suffix) { return @"Local\EldenRingPvPTracker.GameLauncher." + scope + "." + suffix; }
        private static void Context() {
            family = Native.PackageFamily();
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (String.IsNullOrEmpty(local) || !Path.IsPathRooted(local)) throw new InvalidOperationException();
            if (family != null) {
                scope = family;
                stateDirectory = Path.Combine(local, "Packages", family, "LocalState", "GameLauncher");
            } else {
                root = Directory.GetParent(Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\')).FullName).FullName;
                if (!File.Exists(Path.Combine(root, "ELDENRING_Tracker.py"))) throw new InvalidOperationException();
                using (SHA256 hash = SHA256.Create()) {
                    scope = "dev-" + BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(root.ToLowerInvariant())))
                        .Replace("-", "").ToLowerInvariant().Substring(0, 16);
                }
                stateDirectory = Path.Combine(local, "Elden Ring PvP Tracker", "GameLauncher", scope);
            }
        }
        private static bool Enabled() {
            try {
                var settings = Json.Deserialize<Dictionary<string, object>>(Read(Path.Combine(stateDirectory, "config.json")));
                return settings.ContainsKey("version") && settings["version"] is int && (int)settings["version"] == 1 &&
                    settings.ContainsKey("enabled") && settings["enabled"] is bool && (bool)settings["enabled"];
            } catch { return false; }
        }
        private static string Read(string path) {
            // Atomic replacement must remain possible while a snapshot is read.
            using (FileStream file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (StreamReader reader = new StreamReader(file, Encoding.UTF8)) return reader.ReadToEnd();
        }
        private static void Save(string name, object value) {
            string path = Path.Combine(stateDirectory, name);
            string pending = path + ".pending";
            File.WriteAllText(pending, Json.Serialize(value), new UTF8Encoding(false));
            for (int attempt = 0; ; attempt++) {
                try {
                    if (File.Exists(path)) File.Replace(pending, path, null);
                    else File.Move(pending, path);
                    return;
                } catch (IOException) {
                    if (attempt >= 9) throw;
                    Thread.Sleep(50);
                }
            }
        }
        internal static bool TrackerRunning() {
            try { using (Mutex existing = Mutex.OpenExisting(TrackerInstance)) { return true; } }
            catch (WaitHandleCannotBeOpenedException) { }
            // Compatibility with a tracker opened before the singleton was introduced.
            try {
                using (TcpClient client = new TcpClient()) {
                    IAsyncResult pending = client.BeginConnect("127.0.0.1", 5000, null, null);
                    using (pending.AsyncWaitHandle) {
                        if (!pending.AsyncWaitHandle.WaitOne(150)) return false;
                        client.EndConnect(pending);
                        return true;
                    }
                }
            } catch (SocketException) { return false; }
        }
        private static bool Launch(EventWaitHandle stop) {
            if (family != null) {
                object manager = Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C")));
                try {
                    uint pid;
                    // NOERRORUI | NOSPLASHSCREEN; the entry point also skips opening its interface.
                    int result = ((IApplicationActivationManager)manager).ActivateApplication(
                        family + "!Tracker", "--game-auto-launch", 6, out pid);
                    if (result < 0) Marshal.ThrowExceptionForHR(result);
                } finally { Marshal.ReleaseComObject(manager); }
            } else {
                string python = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
                if (!File.Exists(python)) return false;
                ProcessStartInfo info = new ProcessStartInfo(python,
                    "\"" + Path.Combine(root, "ELDENRING_Tracker.py") + "\" --game-auto-launch");
                info.WorkingDirectory = root; info.UseShellExecute = false; info.CreateNoWindow = true;
                using (Process child = Process.Start(info)) { }
            }
            for (int attempt = 0; attempt < 300; attempt++) {
                if (TrackerRunning()) return true;
                if (stop.WaitOne(100)) return false;
            }
            return false;
        }
        [STAThread]
        private static int Main() {
            try {
                Context();
                if (!Enabled()) return 0;
                bool created;
                using (Mutex instance = new Mutex(false, Name("Instance"), out created)) {
                    if (!created) return 0;
                    using (EventWaitHandle stop = new EventWaitHandle(false, EventResetMode.ManualReset, Name("Stop")))
                    using (EventWaitHandle suppress = new EventWaitHandle(false, EventResetMode.AutoReset, Name("Suppress")))
                    using (Mutex launchLock = new Mutex(false, @"Local\EldenRingPvPTracker.GameLaunch.v1")) {
                        LaunchGate gate;
                        string checkpoint = Path.Combine(stateDirectory, "session.json");
                        if (File.Exists(checkpoint)) {
                            // Fail closed on a corrupt checkpoint: do not undo a manual Quit.
                            gate = Json.Deserialize<LaunchGate>(Read(checkpoint));
                            if (gate == null) throw new InvalidOperationException();
                        } else gate = new LaunchGate();
                        Save("status.json", new { reason = (string)null, updatedUtc = DateTime.UtcNow.ToString("o") });
                        string previous = Json.Serialize(gate), previousReason = "";
                        long nextHealth = 0;
                        bool pendingSuppress = false;
                        do {
                            if (!Enabled()) break;
                            pendingSuppress |= suppress.WaitOne(0);
                            string game = Native.GameSession();
                            string reason = game == null ? "detection_unavailable" : null;
                            long now = DateTime.UtcNow.Ticks;
                            if (gate.ShouldLaunch(game, TrackerRunning(), pendingSuppress, now)) {
                                bool owns = false;
                                try {
                                    try { owns = launchLock.WaitOne(0); }
                                    catch (AbandonedMutexException) { owns = true; }
                                    if (owns && !stop.WaitOne(0) && Enabled()) {
                                        if (TrackerRunning()) gate.Handled = true;
                                        else {
                                            gate.Attempt(now);
                                            Save("session.json", gate);
                                            try { gate.Handled = Launch(stop); }
                                            catch { gate.Handled = false; }
                                        }
                                    }
                                } finally { if (owns) launchLock.ReleaseMutex(); }
                            }
                            if (game != null) pendingSuppress = false;
                            if (game != null && game.Length > 0 && !gate.Handled && gate.Attempts > 0) reason = "launch_failed";
                            string current = Json.Serialize(gate);
                            if (current != previous) { Save("session.json", gate); previous = current; }
                            if (reason != previousReason || now >= nextHealth) {
                                Save("status.json", new { reason = reason, updatedUtc = DateTime.UtcNow.ToString("o") });
                                previousReason = reason; nextHealth = now + TimeSpan.FromSeconds(30).Ticks;
                            }
                        } while (!stop.WaitOne(2000));
                    }
                }
                return 0;
            } catch {
                try { Save("status.json", new { reason = "launcher_failed", updatedUtc = DateTime.UtcNow.ToString("o") }); } catch { }
                return 1;
            }
        }
    }
}
