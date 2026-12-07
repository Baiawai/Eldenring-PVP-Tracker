// Isolated transport tests: no Steam, ETW, user data or elevation.
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Threading;

static class SteamNativePipesHarness {
    static readonly Encoding Utf8 = new UTF8Encoding(false);
    static int checks;

    static void Check(bool condition, string message) {
        if (!condition) throw new Exception(message);
        checks++;
    }

    static string Name() { return "EldenTracker-LocalContract-" + Guid.NewGuid().ToString("N"); }

    static NamedPipeServerStream Server(string name, PipeDirection direction) {
        return new NamedPipeServerStream(name, direction, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous);
    }

    static void ExpectTimeout(Action action, string message) {
        var clock = Stopwatch.StartNew();
        bool timedOut = false;
        try { action(); } catch (TimeoutException) { timedOut = true; }
        Check(timedOut, message + " should time out");
        Check(clock.ElapsedMilliseconds >= 150 && clock.ElapsedMilliseconds < 2500, message + " timeout was not bounded");
    }

    static void Utf8AndEof() {
        string name = Name();
        using (var dataServer = Server(name, PipeDirection.In))
        using (var commandServer = Server(name + "-cmd", PipeDirection.Out)) {
            var dataReady = dataServer.BeginWaitForConnection(null, null);
            var commandReady = commandServer.BeginWaitForConnection(null, null);
            using (var pair = NativeSteamPipes.Connect(name, 3000)) {
                dataServer.EndWaitForConnection(dataReady);
                commandServer.EndWaitForConnection(commandReady);
                string text = "Éléonore 🐺", large = new string('é', 70000) + "🐺";
                string received = null, receivedLarge = null;
                int firstByte = -1, secondByte = -1;
                Exception readError = null;
                var dataReader = new Thread(() => {
                    try {
                        // Check the leading UTF-8 bytes directly; a StreamReader
                        // would otherwise consume an unwanted BOM transparently.
                        firstByte = dataServer.ReadByte();
                        secondByte = dataServer.ReadByte();
                        using (var reader = new StreamReader(dataServer, Encoding.UTF8, true, 128, true)) {
                            received = reader.ReadLine();
                            receivedLarge = reader.ReadLine();
                        }
                    } catch (Exception error) { readError = error; }
                });
                dataReader.IsBackground = true;
                dataReader.Start();
                pair.DataWriter.WriteLine(text);
                pair.DataWriter.WriteLine(large);
                Check(dataReader.Join(3000), "data reader did not complete");
                Check(readError == null && firstByte == 0xC3 && secondByte == 0x89 && received == text.Substring(1),
                      "UTF-8 data or BOM mismatch");
                Check(receivedLarge == large, "large UTF-8 line was truncated");

                byte[] payload = Utf8.GetBytes("名🐉\r\n__shutdown__\n");
                Exception writeError = null;
                var commandWriter = new Thread(() => {
                    try {
                        // Deliberately split multi-byte characters across reads.
                        for (int i = 0; i < payload.Length; i++) {
                            commandServer.Write(payload, i, 1);
                            commandServer.Flush();
                        }
                        commandServer.Dispose();
                    } catch (Exception error) { writeError = error; }
                });
                commandWriter.IsBackground = true;
                commandWriter.Start();
                Check(pair.CommandReader.ReadLine() == "名🐉", "fragmented UTF-8 command mismatch");
                Check(pair.CommandReader.ReadLine() == "__shutdown__", "shutdown command mismatch");
                Check(pair.CommandReader.ReadLine() == null, "command pipe closure must signal EOF");
                Check(commandWriter.Join(3000) && writeError == null, "command writer did not complete");
            }
        }
    }

    static void MissingAndBusyTimeouts() {
        string missing = Name();
        ExpectTimeout(() => { using (var pipe = NativePipeStream.Open(missing, true, 300)) { } }, "missing pipe");

        string name = Name();
        using (var server = Server(name, PipeDirection.In)) {
            var ready = server.BeginWaitForConnection(null, null);
            using (var first = NativePipeStream.Open(name, true, 3000)) {
                server.EndWaitForConnection(ready);
                ExpectTimeout(() => { using (var second = NativePipeStream.Open(name, true, 300)) { } }, "busy pipe");
            }
        }
    }

    static void PartialConnectionCleanup() {
        string name = Name();
        using (var server = Server(name, PipeDirection.In)) {
            var ready = server.BeginWaitForConnection(null, null);
            ExpectTimeout(() => { using (var pair = NativeSteamPipes.Connect(name, 300)) { } }, "missing command pipe");
            server.EndWaitForConnection(ready);
            Check(server.ReadByte() == -1, "first pipe remained open after the second failed");
        }
    }

    static void ClosedDataPipe() {
        string name = Name();
        using (var dataServer = Server(name, PipeDirection.In))
        using (var commandServer = Server(name + "-cmd", PipeDirection.Out)) {
            var dataReady = dataServer.BeginWaitForConnection(null, null);
            var commandReady = commandServer.BeginWaitForConnection(null, null);
            using (var pair = NativeSteamPipes.Connect(name, 3000)) {
                dataServer.EndWaitForConnection(dataReady);
                commandServer.EndWaitForConnection(commandReady);
                dataServer.Dispose();
                bool failed = false;
                try { pair.DataWriter.WriteLine("data"); } catch (IOException) { failed = true; }
                Check(failed, "a write to a disconnected pipe must not succeed silently");
            }
        }
    }

    static void BinaryOffsets() {
        string name = Name();
        using (var dataServer = Server(name, PipeDirection.In))
        using (var commandServer = Server(name + "-cmd", PipeDirection.Out)) {
            var dataReady = dataServer.BeginWaitForConnection(null, null);
            var commandReady = commandServer.BeginWaitForConnection(null, null);
            using (var output = NativePipeStream.Open(name, true, 3000))
            using (var input = NativePipeStream.Open(name + "-cmd", false, 3000)) {
                dataServer.EndWaitForConnection(dataReady);
                commandServer.EndWaitForConnection(commandReady);
                byte[] received = new byte[3];
                Exception failure = null;
                var receiver = new Thread(() => {
                    try {
                        int position = 0;
                        while (position < received.Length) {
                            int count = dataServer.Read(received, position, received.Length - position);
                            if (count == 0) break;
                            position += count;
                        }
                    } catch (Exception error) { failure = error; }
                });
                receiver.IsBackground = true;
                receiver.Start();
                output.Write(new byte[] { 99, 10, 20, 30, 99 }, 2, 0);
                output.Write(new byte[] { 99, 10, 20, 30, 99 }, 1, 3);
                Check(receiver.Join(3000), "offset receiver did not complete");
                Check(failure == null && received[0] == 10 && received[1] == 20 && received[2] == 30,
                      "offset write mismatch");

                var sender = new Thread(() => {
                    try { commandServer.Write(new byte[] { 40, 50, 60 }, 0, 3); commandServer.Flush(); }
                    catch (Exception error) { failure = error; }
                });
                sender.IsBackground = true;
                sender.Start();
                byte[] buffer = { 99, 99, 99, 99, 99, 99, 99 };
                Check(input.Read(buffer, 2, 0) == 0, "zero-length read must not block");
                int total = 0;
                while (total < 3) {
                    int count = input.Read(buffer, 2 + total, 3 - total);
                    if (count == 0) break;
                    total += count;
                }
                Check(sender.Join(3000) && failure == null, "offset sender did not complete");
                Check(total == 3 && buffer[0] == 99 && buffer[1] == 99 && buffer[2] == 40 &&
                      buffer[3] == 50 && buffer[4] == 60 && buffer[5] == 99, "offset read mismatch");
                bool invalid = false;
                try { output.Write(new byte[2], 1, 2); } catch (ArgumentException) { invalid = true; }
                Check(invalid, "invalid buffer range was accepted");
            }
        }
    }

    static void RejectInvalidNames() {
        foreach (string name in new[] { "", "bad/name", "bad\\name", "bad:name", "bad\0name" }) {
            bool rejected = false;
            try { using (var pipe = NativePipeStream.Open(name, true, 300)) { } }
            catch (ArgumentException) { rejected = true; }
            Check(rejected, "invalid pipe name was accepted");
        }
    }

    static int Main() {
        try {
            Utf8AndEof();
            MissingAndBusyTimeouts();
            PartialConnectionCleanup();
            ClosedDataPipe();
            BinaryOffsets();
            RejectInvalidNames();
            Console.WriteLine("PASS checks=" + checks);
            return 0;
        } catch (Exception error) {
            Console.WriteLine("FAIL " + error.GetType().Name + " " + error.Message);
            return 1;
        }
    }
}
