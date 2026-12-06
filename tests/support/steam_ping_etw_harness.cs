using System;
using System.Net;
using SteamP2PInfo;
using Microsoft.Diagnostics.Tracing.Session;

namespace Microsoft.Diagnostics.Tracing.Parsers {
    public class KernelTraceEventParser {
        [Flags] public enum Keywords { NetworkTCPIP = 1 }
        public event Action<Kernel.UdpIpTraceData> UdpIpSend;
        public event Action<Kernel.UdpIpTraceData> UdpIpRecv;
    }
}
namespace Microsoft.Diagnostics.Tracing.Parsers.Kernel {
    public class UdpIpTraceData {
        public int size, dport, sport;
        public IPAddress daddr, saddr;
        public double TimeStampRelativeMSec;
    }
}
namespace Microsoft.Diagnostics.Tracing.Session {
    public class FakeSource {
        public readonly Microsoft.Diagnostics.Tracing.Parsers.KernelTraceEventParser Kernel =
            new Microsoft.Diagnostics.Tracing.Parsers.KernelTraceEventParser();
        public void Process() { }
    }
    public class TraceEventSession : IDisposable {
        public static bool FailEnable;
        public static int Created, Disposed;
        public readonly FakeSource Source = new FakeSource();
        public TraceEventSession(string name) { Created++; }
        public static bool? IsElevated() { return true; }
        public void EnableKernelProvider(Microsoft.Diagnostics.Tracing.Parsers.KernelTraceEventParser.Keywords flags) {
            if (FailEnable) throw new InvalidOperationException("synthetic start failure");
        }
        public void Dispose() { Disposed++; }
    }
}
internal static class SteamPingEtwHarness {
    static int Main(string[] args) {
        if (args[0] == "failed-start") {
            TraceEventSession.FailEnable = true;
            try { ETWPingMonitor.Start(); return 1; } catch (InvalidOperationException) { }
            ETWPingMonitor.Stop();
            return !ETWPingMonitor.Running && TraceEventSession.Created == 1 && TraceEventSession.Disposed == 1 ? 0 : 2;
        }
        if (args[0] == "start-stop") {
            ETWPingMonitor.Start(); ETWPingMonitor.Start();
            if (!ETWPingMonitor.Running || TraceEventSession.Created != 1) return 3;
            ETWPingMonitor.Stop(); ETWPingMonitor.Stop();
            return !ETWPingMonitor.Running && TraceEventSession.Disposed == 1 ? 0 : 4;
        }
        return 5;
    }
}
