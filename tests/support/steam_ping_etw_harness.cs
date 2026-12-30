using System;
using System.Net;
using System.Threading;
using SteamP2PInfo;
using Microsoft.Diagnostics.Tracing.Session;

namespace Microsoft.Diagnostics.Tracing.Parsers {
    public class KernelTraceEventParser {
        [Flags] public enum Keywords { NetworkTCPIP = 1 }
        public event Action<Kernel.UdpIpTraceData> UdpIpSend;
        public event Action<Kernel.UdpIpTraceData> UdpIpRecv;
        public void Reply(double time) {
            UdpIpSend(new Kernel.UdpIpTraceData { size=56, daddr=IPAddress.Loopback, dport=1234, TimeStampRelativeMSec=time });
            UdpIpRecv(new Kernel.UdpIpTraceData { size=68, saddr=IPAddress.Loopback, sport=1234, TimeStampRelativeMSec=time+35 });
        }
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
        public static FakeSource Current;
        public TraceEventSession(string name) { Created++; Current = Source; }
        public static bool? IsElevated() { return true; }
        public void EnableKernelProvider(Microsoft.Diagnostics.Tracing.Parsers.KernelTraceEventParser.Keywords flags) {
            if (FailEnable) throw new InvalidOperationException("synthetic start failure");
        }
        public void Dispose() { Disposed++; }
    }
}
internal static class SteamPingEtwHarness {
    static int Main(string[] args) {
        if (args[0] == "event-thread-return") {
            using (var started = new ManualResetEvent(false))
            using (var finish = new ManualResetEvent(false)) {
                var thread = new Thread(() => ETWPingMonitor.RunEventPump(() => {
                    started.Set(); finish.WaitOne();
                }));
                thread.IsBackground = true;
                thread.Start();
                if (!started.WaitOne(3000) || ETWPingMonitor.EventThreadState != "event_thread_started" || ETWPingMonitor.Running) return 6;
                finish.Set();
                if (!thread.Join(3000) || ETWPingMonitor.EventThreadState != "event_thread_returned" || ETWPingMonitor.Running) return 7;
                return 0;
            }
        }
        if (args[0] == "event-thread-failed") {
            try { ETWPingMonitor.RunEventPump(() => { throw new InvalidOperationException("synthetic"); }); return 8; }
            catch (InvalidOperationException) {
                return ETWPingMonitor.EventThreadState == "event_thread_failed" && !ETWPingMonitor.Running ? 0 : 9;
            }
        }
        if (args[0] == "failed-start") {
            TraceEventSession.FailEnable = true;
            try { ETWPingMonitor.Start(); return 1; } catch (InvalidOperationException) { }
            ETWPingMonitor.Stop();
            return !ETWPingMonitor.Running && TraceEventSession.Created == 1 && TraceEventSession.Disposed == 1 ? 0 : 2;
        }
        if (args[0] == "start-stop") {
            ETWPingMonitor.Start(); ETWPingMonitor.Start();
            if (!ETWPingMonitor.Running || TraceEventSession.Created != 1) return 3;
            ETWPingMonitor.Register(1);
            if (ETWPingMonitor.GetAveragePing(1) != 0) return 10;
            ulong key = (1234UL << 32) | BitConverter.ToUInt32(IPAddress.Loopback.GetAddressBytes(), 0);
            int sample;
            ETWPingMonitor.Register(key);
            if (ETWPingMonitor.GetPing(key, out sample) != -1 || sample != 0) return 12;
            TraceEventSession.Current.Kernel.Reply(100);
            if (ETWPingMonitor.GetPing(key, out sample) != 35 || sample != 1) return 13;
            if (ETWPingMonitor.GetPing(key, out sample) != 35 || sample != 1) return 14;
            TraceEventSession.Current.Kernel.Reply(200);
            if (ETWPingMonitor.GetPing(key, out sample) != 35 || sample != 2) return 15;
            ETWPingMonitor.Stop(); ETWPingMonitor.Stop();
            if (ETWPingMonitor.Running || TraceEventSession.Disposed != 1) return 4;
            ETWPingMonitor.Start();
            if (!ETWPingMonitor.Running || ETWPingMonitor.GetAveragePing(1) != -1) return 11;
            ETWPingMonitor.Stop();
            return TraceEventSession.Created == 2 && TraceEventSession.Disposed == 2 ? 0 : 12;
        }
        return 5;
    }
}
