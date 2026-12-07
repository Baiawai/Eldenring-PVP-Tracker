using System;
using System.Diagnostics;

static class SteamGameProcessDisposalHarness {
    sealed class TrackedProcess : Process {
        internal int DisposeCalls;
        internal bool ThrowOnDispose;

        protected override void Dispose(bool disposing) {
            if (disposing) {
                DisposeCalls++;
                if (ThrowOnDispose) throw new InvalidOperationException("synthetic cleanup failure");
            }
            base.Dispose(disposing);
        }
    }

    static int Main() {
        if (TrackerSteamPeers.HasGameProcessAndDispose(new Process[0])) return 1;

        var first = new TrackedProcess();
        var failing = new TrackedProcess { ThrowOnDispose = true };
        var last = new TrackedProcess();
        if (!TrackerSteamPeers.HasGameProcessAndDispose(new Process[] { first, failing, last })) return 2;
        if (first.DisposeCalls != 1 || failing.DisposeCalls != 1 || last.DisposeCalls != 1) return 3;
        return 0;
    }
}
