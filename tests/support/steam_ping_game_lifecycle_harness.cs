// Compiled only by the test. Exercise TrackerSteamPeers.Main without an
// actual game, a Steam client, ETW, named pipes, or administrator access.
using System;
using System.IO;
using System.Threading;
using Microsoft.Diagnostics.Tracing.Session;
using SteamP2PInfo;

sealed class Process : IDisposable {
    int completed;
    public bool HasExited { get { return completed == 3; } }
    public static Process GetProcessById(int id) { return new Process(); }
    public static Process[] GetProcessesByName(string name) {
        // Each game ends before its first poll. The next game appears
        // during the wait, only after the previous Steam session is closed.
        return SteamAPI.Open ? new Process[0] : new[] { new Process() };
    }
    public bool WaitForExit(int milliseconds) {
        completed++;
        if (milliseconds <= 0 || SteamAPI.Open || ETWPingMonitor.Running ||
            TraceEventSession.Created != completed || TraceEventSession.Disposed != completed)
            Environment.Exit(21);
        return HasExited;
    }
    public void Dispose() { }
}

static class SteamAPI {
    internal static bool Open;
    internal static bool Init() {
        if (Open || !ETWPingMonitor.Running) Environment.Exit(22);
        Open = true;
        return true;
    }
    internal static void Shutdown() {
        if (!Open) Environment.Exit(23);
        Open = false;
    }
    internal static void RunCallbacks() { Environment.Exit(24); }
}

sealed class NativeSteamPipes : IDisposable {
    sealed class WaitingReader : TextReader {
        public override string ReadLine() { Thread.Sleep(Timeout.Infinite); return null; }
    }
    internal readonly TextReader CommandReader = new WaitingReader();
    internal readonly TextWriter DataWriter = Console.Out;
    internal static NativeSteamPipes Connect(string name, int timeout) { return new NativeSteamPipes(); }
    public void Dispose() { }
}
