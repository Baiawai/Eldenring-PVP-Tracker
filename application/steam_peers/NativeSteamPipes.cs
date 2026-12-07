// Synchronous local-pipe transport for the elevated ping reader.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

internal sealed class NativePipeStream : Stream {
    const uint GenericRead = 0x80000000;
    const uint GenericWrite = 0x40000000;
    const uint OpenExisting = 3;
    const int ErrorFileNotFound = 2;
    const int ErrorBrokenPipe = 109;
    const int ErrorPipeBusy = 231;
    const int ErrorNoData = 232;
    const int ErrorPipeNotConnected = 233;

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFileW(string path, uint access, uint share,
        IntPtr attributes, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool WaitNamedPipeW(string path, uint timeout);
    [DllImport("kernel32.dll", SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool ReadFile(SafeFileHandle handle, IntPtr buffer, uint count,
        out uint bytesRead, IntPtr overlapped);
    [DllImport("kernel32.dll", SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool WriteFile(SafeFileHandle handle, IntPtr buffer, uint count,
        out uint bytesWritten, IntPtr overlapped);

    readonly SafeFileHandle handle;
    readonly bool write;
    bool disposed;

    NativePipeStream(SafeFileHandle handle, bool write) {
        this.handle = handle;
        this.write = write;
    }

    internal static NativePipeStream Open(string name, bool write, int timeoutMilliseconds) {
        if (String.IsNullOrEmpty(name) || name.Length > 230 ||
            name.IndexOfAny(new[] { '\\', '/', '\0', ':' }) >= 0)
            throw new ArgumentException("Invalid local pipe name", "name");
        if (timeoutMilliseconds <= 0) throw new ArgumentOutOfRangeException("timeoutMilliseconds");
        string path = @"\\.\pipe\" + name;
        var clock = Stopwatch.StartNew();
        for (;;) {
            SafeFileHandle candidate = CreateFileW(path, write ? GenericWrite : GenericRead,
                0, IntPtr.Zero, OpenExisting, 0, IntPtr.Zero);
            if (!candidate.IsInvalid) return new NativePipeStream(candidate, write);
            int error = Marshal.GetLastWin32Error();
            candidate.Dispose();
            long remaining = timeoutMilliseconds - clock.ElapsedMilliseconds;
            if (remaining <= 0) throw new TimeoutException("Local pipe connection timed out");
            int delay = (int)Math.Min(remaining, 50);
            if (error == ErrorPipeBusy) {
                // A server can disappear between CreateFile and WaitNamedPipe.
                // Back off on an immediate failure instead of spinning.
                if (!WaitNamedPipeW(path, (uint)delay)) Thread.Sleep(delay);
            } else if (error == ErrorFileNotFound) {
                Thread.Sleep(delay);
            } else {
                throw PipeError("Local pipe connection failed", error);
            }
        }
    }

    static IOException PipeError(string message, int error) {
        return new IOException(message, unchecked((int)(0x80070000u | (uint)error)));
    }
    void CheckOpen() { if (disposed || handle.IsClosed) throw new ObjectDisposedException("NativePipeStream"); }
    static void CheckBuffer(byte[] buffer, int offset, int count) {
        if (buffer == null) throw new ArgumentNullException("buffer");
        if (offset < 0) throw new ArgumentOutOfRangeException("offset");
        if (count < 0) throw new ArgumentOutOfRangeException("count");
        if (offset > buffer.Length || count > buffer.Length - offset) throw new ArgumentException("Invalid buffer range");
    }
    public override bool CanRead { get { return !disposed && !write; } }
    public override bool CanWrite { get { return !disposed && write; } }
    public override bool CanSeek { get { return false; } }
    public override long Length { get { throw new NotSupportedException(); } }
    public override long Position { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
    public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); }
    public override void SetLength(long value) { throw new NotSupportedException(); }
    // Like PipeStream.Flush, do not call FlushFileBuffers: waiting for the
    // other end to drain the pipe can deadlock during shutdown.
    public override void Flush() { CheckOpen(); if (!write) throw new NotSupportedException(); }

    public override int Read(byte[] buffer, int offset, int count) {
        CheckBuffer(buffer, offset, count); CheckOpen();
        if (write) throw new NotSupportedException();
        if (count == 0) return 0;
        GCHandle pinned = GCHandle.Alloc(buffer, GCHandleType.Pinned);
        try {
            uint read;
            if (!ReadFile(handle, IntPtr.Add(pinned.AddrOfPinnedObject(), offset), (uint)count, out read, IntPtr.Zero)) {
                int error = Marshal.GetLastWin32Error();
                if (error == ErrorBrokenPipe || error == ErrorNoData || error == ErrorPipeNotConnected) return 0;
                throw PipeError("Local pipe read failed", error);
            }
            return checked((int)read);
        } finally { pinned.Free(); }
    }

    public override void Write(byte[] buffer, int offset, int count) {
        CheckBuffer(buffer, offset, count); CheckOpen();
        if (!write) throw new NotSupportedException();
        if (count == 0) return;
        GCHandle pinned = GCHandle.Alloc(buffer, GCHandleType.Pinned);
        try {
            while (count > 0) {
                uint written;
                if (!WriteFile(handle, IntPtr.Add(pinned.AddrOfPinnedObject(), offset), (uint)count, out written, IntPtr.Zero))
                    throw PipeError("Local pipe write failed", Marshal.GetLastWin32Error());
                if (written == 0 || written > count) throw new IOException("Local pipe write made no progress");
                offset += (int)written; count -= (int)written;
            }
        } finally { pinned.Free(); }
    }

    protected override void Dispose(bool disposing) {
        try { if (!disposed) { disposed = true; handle.Dispose(); } }
        finally { base.Dispose(disposing); }
    }
}

internal sealed class NativeSteamPipes : IDisposable {
    internal readonly StreamWriter DataWriter;
    internal readonly StreamReader CommandReader;

    NativeSteamPipes(StreamWriter writer, StreamReader reader) {
        DataWriter = writer; CommandReader = reader;
    }
    internal static NativeSteamPipes Connect(string name, int timeoutMilliseconds) {
        NativePipeStream data = null, command = null;
        StreamWriter writer = null;
        StreamReader reader = null;
        try {
            data = NativePipeStream.Open(name, true, timeoutMilliseconds);
            command = NativePipeStream.Open(name + "-cmd", false, timeoutMilliseconds);
            writer = new StreamWriter(data, new UTF8Encoding(false)) { AutoFlush = true };
            data = null;
            reader = new StreamReader(command, Encoding.UTF8);
            command = null;
            return new NativeSteamPipes(writer, reader);
        } catch {
            // Cleanup both halves even if one disposal fails, retaining the
            // original connection error for the parent diagnostic.
            try { if (reader != null) reader.Dispose(); } catch (Exception) { }
            try { if (writer != null) writer.Dispose(); } catch (Exception) { }
            try { if (command != null) command.Dispose(); } catch (Exception) { }
            try { if (data != null) data.Dispose(); } catch (Exception) { }
            throw;
        }
    }
    public void Dispose() {
        try { CommandReader.Dispose(); }
        finally { DataWriter.Dispose(); }
    }
}
