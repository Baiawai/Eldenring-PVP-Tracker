using System;
using System.IO;
using System.IO.Pipes;
using System.Threading;

internal static class SteamPeerCommandHarness {
    static int Main(string[] args) {
        string scenario = args[0];
        int dispatched = 0, disconnected = 0;
        if (scenario == "shutdown" || scenario == "eof" || scenario == "ordinary") {
            string lines = scenario == "shutdown" ? "__shutdown__\n42\n" :
                           scenario == "ordinary" ? "__shutdown__\n" : "42\n";
            SteamPeerCommandLoop.Run(new StringReader(lines), line => dispatched++, () => disconnected++, scenario != "ordinary");
            int expectedDispatch = scenario == "shutdown" ? 0 : 1;
            int expectedDisconnect = scenario == "ordinary" ? 0 : 1;
            return dispatched == expectedDispatch && disconnected == expectedDisconnect ? 0 : 1;
        }
        if (scenario == "pipe-close") {
            string name = "tracker-test-" + Guid.NewGuid().ToString("N");
            using (var server = new NamedPipeServerStream(name, PipeDirection.Out, 1))
            using (var client = new NamedPipeClientStream(".", name, PipeDirection.In))
            using (var exited = new ManualResetEvent(false)) {
                var connect = new Thread(() => server.WaitForConnection());
                connect.Start(); client.Connect(5000); connect.Join();
                var reader = new Thread(() => SteamPeerCommandLoop.Run(new StreamReader(client),
                    line => Interlocked.Increment(ref dispatched), () => exited.Set(), true));
                reader.IsBackground = true; reader.Start();
                server.Dispose();
                if (!exited.WaitOne(5000)) return 2;
                return dispatched == 0 ? 0 : 3;
            }
        }
        return 4;
    }
}
