using System;
using System.Diagnostics;
using System.Threading;
using System.Web.Script.Serialization;

namespace EldenTracker {
    internal static class LauncherTests {
        private static void Check(bool value, string message) { if (!value) throw new Exception(message); }
        private static int Main(string[] args) {
            if (args.Length > 0) { Thread.Sleep(30000); return 0; }
            LaunchGate gate = new LaunchGate();
            Check(!gate.ShouldLaunch("", false, false, 0), "game absent");
            Check(gate.ShouldLaunch("123:456", false, false, 0), "game starts");
            gate.Handled = true;
            Check(!gate.ShouldLaunch("123:456", false, false, 1), "manual quit must be respected");
            var json = new JavaScriptSerializer();
            gate = json.Deserialize<LaunchGate>(json.Serialize(gate));
            Check(!gate.ShouldLaunch("123:456", false, false, 2), "helper restart must respect manual quit");
            Check(!gate.ShouldLaunch(null, false, false, 3), "unknown snapshot does not reset state");
            Check(!gate.ShouldLaunch("123:456", false, false, 4), "unknown snapshot does not rearm");
            Check(!gate.ShouldLaunch("", false, false, 5), "game closes");
            Check(gate.ShouldLaunch("123:789", false, false, 6), "new process start time rearms reused PID");
            Check(!gate.ShouldLaunch("123:789", true, false, 7), "already open tracker");
            Check(!gate.ShouldLaunch("123:789", false, false, 8), "do not relaunch existing tracker after it closes");
            Check(!gate.ShouldLaunch("999:1", false, true, 9), "manual quit event wins detection race");
            Check(gate.ShouldLaunch("999:2", false, false, 10), "next game after quit");
            gate.Attempt(10);
            Check(!gate.ShouldLaunch("999:2", false, false, 11), "retry cooldown");
            for (int i = 1; i < 3; i++) {
                Check(gate.ShouldLaunch("999:2", false, false, gate.RetryAfter), "bounded retry");
                gate.Attempt(gate.RetryAfter);
            }
            Check(!gate.ShouldLaunch("999:2", false, false, long.MaxValue), "no infinite launch loop");
            Check(gate.ShouldLaunch("999:3", false, false, long.MaxValue), "new game after failures");

            // A harmless child named eldenring.exe exercises the real Toolhelp API.
            using (Process child = Process.Start(new ProcessStartInfo(
                    typeof(LauncherTests).Assembly.Location, "--fixture-child") { UseShellExecute = false, CreateNoWindow = true })) {
                try {
                    string snapshot = Native.GameSession();
                    Check(snapshot != null && snapshot.Contains(child.Id.ToString() + ":"), "child must be detected");
                    child.Kill(); child.WaitForExit();
                    snapshot = Native.GameSession();
                    Check(snapshot != null && !snapshot.Contains(child.Id.ToString() + ":"), "closed child must disappear");
                } finally { if (!child.HasExited) { child.Kill(); child.WaitForExit(); } }
            }
            Console.WriteLine("Launch policy, restart checkpoint, retry limits and real Windows process detection passed.");
            return 0;
        }
    }
}
