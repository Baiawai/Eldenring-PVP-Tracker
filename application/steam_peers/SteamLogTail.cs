// Read Steam's IPC log without changing it or reading game memory.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

public static class SteamLogEvents {
    static readonly Regex Ids = new Regex(@"\[U:1:(\d+)\]", RegexOptions.Compiled);

    public static void ProcessLine(string line, IDictionary<ulong, DateTime> candidates, DateTime now) {
        if (line.IndexOf("eldenring", StringComparison.OrdinalIgnoreCase) < 0) return;
        if (line.Contains("LeaveLobby")) { candidates.Clear(); return; }
        Match match = Ids.Match(line);
        ulong number;
        if (!match.Success || !UInt64.TryParse(match.Groups[1].Value, out number) || number > UInt32.MaxValue) return;
        ulong id = 0x0110000100000000UL + number;
        if (line.Contains("BeginAuthSession")) candidates[id] = now;
        else if (line.Contains("EndAuthSession")) candidates.Remove(id);
    }
}

// Lobby ownership is only a Steam observation, not proof of the world host.
// Suppress ambiguous, expired, malformed and stale observations.
public sealed class SteamLobbyOwners {
    static readonly Regex Process = new Regex(@"\beldenring(?:\.exe)?(?=[:\s])", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    static readonly Regex Call = new Regex(@"\bIClientMatchmaking::GetLobbyOwner\s*\(\s*(\[L:1:\d{1,10}\]|\d{1,20})\s*,?\s*\)\s*=\s*(\[U:1:\d{1,10}\]|\d{1,20})(?=\s|,|$)", RegexOptions.Compiled);
    static readonly Regex Steam3User = new Regex(@"^\[U:1:(\d{1,10})\]$", RegexOptions.Compiled);
    static readonly Regex Steam3Lobby = new Regex(@"^\[L:1:(\d{1,10})\]$", RegexOptions.Compiled);
    const ulong UserBase = 0x0110000100000000UL;
    const ulong LobbyBase = 0x0184000000000000UL;
    const int MaxLobbies = 32;
    static readonly TimeSpan Lifetime = TimeSpan.FromSeconds(120);
    sealed class Entry { public ulong Owner; public DateTime At; }
    readonly Dictionary<ulong, Entry> lobbies = new Dictionary<ulong, Entry>();
    bool overflow;
    long revision;
    long? departedRevision;
    DateTime departedAt;
    long? expiredRevision;
    DateTime expiredAt;
    DateTime expiredSeenAt;
    ulong expiredOwner;
    ulong expiredLobby;

    // Opaque process-local generation; it exposes no lobby or player ID.
    // A caller can detect a leave/rejoin or owner change even when Steam
    // writes both events before the next snapshot is emitted.
    public long Revision { get { return revision; } }
    public long? DepartedRevision(DateTime now) {
        return departedRevision.HasValue && now >= departedAt && now - departedAt <= TimeSpan.FromDays(1)
            ? departedRevision : null;
    }
    public double? DepartedAt(DateTime now) {
        if (!DepartedRevision(now).HasValue) return null;
        DateTime epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        return (departedAt.ToUniversalTime() - epoch).TotalSeconds;
    }
    public long? ExpiredRevision(DateTime now) {
        return expiredRevision.HasValue && now >= expiredAt && now - expiredAt <= TimeSpan.FromDays(1)
            ? expiredRevision : null;
    }
    public double? ExpiredAt(DateTime now) {
        if (!ExpiredRevision(now).HasValue) return null;
        DateTime epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        return (expiredAt.ToUniversalTime() - epoch).TotalSeconds;
    }
    void Changed() { checked { revision++; } }
    public void Clear() {
        if (lobbies.Count > 0 || overflow || departedRevision.HasValue || expiredRevision.HasValue) Changed();
        lobbies.Clear(); overflow = false; departedRevision = null;
        expiredRevision = null; expiredOwner = 0; expiredLobby = 0;
    }
    void Expire(DateTime now) {
        bool unambiguous = !overflow && lobbies.Count == 1;
        foreach (ulong lobby in new List<ulong>(lobbies.Keys))
            if (now < lobbies[lobby].At || now - lobbies[lobby].At > Lifetime) {
                bool ageExpiry = unambiguous && now >= lobbies[lobby].At;
                if (ageExpiry) {
                    // This is an age limit, not a departure or an observed
                    // owner change. Retain the identity locally only so a
                    // subsequent authenticated departure can be recognized.
                    expiredRevision = revision;
                    expiredAt = now;
                    expiredSeenAt = lobbies[lobby].At;
                    expiredOwner = lobbies[lobby].Owner;
                    expiredLobby = lobby;
                } else {
                    expiredRevision = null; expiredOwner = 0; expiredLobby = 0;
                }
                lobbies.Remove(lobby);
                // Expiry alone is not a new lobby generation. If the same
                // lobby/owner returns, a later fight must still recognize that
                // it is the previous fight's observation until refreshed.
                if (!ageExpiry) Changed();
            }
    }
    static bool ParseLobby(string raw, out ulong value) {
        value = 0;
        Match m = Steam3Lobby.Match(raw);
        ulong number;
        if (m.Success) {
            if (!UInt64.TryParse(m.Groups[1].Value, out number) || number == 0 || number > UInt32.MaxValue) return false;
            value = LobbyBase + number; return true;
        }
        return UInt64.TryParse(raw, out value) && (value >> 56) == 1 && ((value >> 52) & 15) == 8 &&
               ((value >> 32) & 0x40000) != 0 && (value & UInt32.MaxValue) != 0;
    }
    static bool ParseUser(string raw, out ulong value) {
        value = 0;
        Match m = Steam3User.Match(raw);
        ulong number;
        if (m.Success) {
            if (!UInt64.TryParse(m.Groups[1].Value, out number) || number == 0 || number > UInt32.MaxValue) return false;
            value = UserBase + number; return true;
        }
        return UInt64.TryParse(raw, out value) && value > UserBase && value <= UserBase + UInt32.MaxValue;
    }
    public void ProcessLine(string line, DateTime now) {
        Match method = Call.Match(line);
        int mention = line.IndexOf("IClientMatchmaking::GetLobbyOwner", StringComparison.Ordinal);
        int leave = line.IndexOf("LeaveLobby", StringComparison.Ordinal);
        int end = line.IndexOf("EndAuthSession", StringComparison.Ordinal);
        int begin = line.IndexOf("BeginAuthSession", StringComparison.Ordinal);
        int first = mention >= 0 ? mention : leave >= 0 ? leave : end >= 0 ? end : begin;
        if (first < 0 || !Process.IsMatch(line.Substring(0, first))) return;
        Expire(now);
        if (leave >= 0) {
            // A preceding authenticated owner departure is still evidence for
            // that fight; a bare lobby leave is never sufficient by itself.
            if (lobbies.Count > 0 || overflow || expiredRevision.HasValue) Clear();
            return;
        }
        if (begin >= 0) {
            // BeginAuthSession may repeat even for the current owner without
            // a departure. Only an already proven EndAuthSession makes a new
            // authentication invalidate the retained departure witness.
            if (departedRevision.HasValue) Clear();
            return;
        }
        if (end >= 0) {
            Match id = Regex.Match(line.Substring(end), @"\[U:1:(\d{1,10})\]");
            ulong owner;
            if (!id.Success || !ParseUser(id.Value, out owner)) {
                // A departure without a usable identity cannot prove that the
                // retained owner stayed continuously authenticated.
                if (lobbies.Count > 0 || expiredRevision.HasValue || departedRevision.HasValue) Clear();
                return;
            }
            {
                if (expiredRevision.HasValue && expiredOwner == owner) {
                    departedRevision = expiredRevision;
                    departedAt = now;
                    expiredRevision = null; expiredOwner = 0; expiredLobby = 0;
                    Changed();
                    return;
                }
                ulong uniqueOwner = Owner(now);
                long oldRevision = revision;
                foreach (ulong lobby in new List<ulong>(lobbies.Keys)) {
                    if (lobbies[lobby].Owner != owner) continue;
                    lobbies.Remove(lobby); Changed();
                }
                if (uniqueOwner != 0 && uniqueOwner == owner && lobbies.Count == 0) {
                    departedRevision = oldRevision;
                    departedAt = now;
                }
            }
            return;
        }
        if (!method.Success) { Clear(); return; }
        ulong key, value;
        if (!ParseLobby(method.Groups[1].Value, out key) || !ParseUser(method.Groups[2].Value, out value)) {
            Clear(); return;
        }
        if (overflow) return;
        if (!lobbies.ContainsKey(key) && lobbies.Count >= MaxLobbies) { Clear(); overflow = true; Changed(); return; }
        bool sameExpiredOwner = expiredRevision.HasValue && expiredOwner == value && expiredLobby == key;
        departedRevision = null; expiredRevision = null; expiredOwner = 0; expiredLobby = 0;
        Entry previous;
        if ((!lobbies.TryGetValue(key, out previous) || previous.Owner != value) && !sameExpiredOwner) Changed();
        lobbies[key] = new Entry { Owner = value, At = now };
    }
    public ulong Owner(DateTime now) {
        Expire(now);
        if (overflow || lobbies.Count != 1) return 0;
        foreach (Entry entry in lobbies.Values) return entry.Owner;
        return 0;
    }
    // The tracker can use this only to continue a previously established
    // invasion: SeenAt remains the real GetLobbyOwner time, so it cannot
    // establish ownership of a later fight from this retained witness.
    public ulong RetainedOwner(DateTime now) {
        Expire(now);
        if (expiredRevision.HasValue && now < expiredAt) { Clear(); return 0; }
        return !overflow && lobbies.Count == 0 && expiredRevision.HasValue && now >= expiredSeenAt
            ? expiredOwner : 0;
    }
    public double? RetainedSeenAt(DateTime now) {
        if (RetainedOwner(now) == 0) return null;
        DateTime epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        return (expiredSeenAt.ToUniversalTime() - epoch).TotalSeconds;
    }
    // Expose the observation time, never an identity, so consumers can
    // reject a lobby owner seen before their current combat/session began.
    public double? SeenAt(DateTime now) {
        Expire(now);
        if (overflow || lobbies.Count != 1) return null;
        DateTime epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        foreach (Entry entry in lobbies.Values) return (entry.At.ToUniversalTime() - epoch).TotalSeconds;
        return null;
    }
}

public sealed class SteamLogTail {
    const int MaxLineBytes = 64 * 1024;
    const int AnchorBytes = 64;
    readonly long initialBytes;
    readonly List<byte> pending = new List<byte>();
    long offset;
    bool initialized, droppingLine;
    bool pollReplaying, pendingReplayed;
    string identity;
    byte[] anchor = new byte[0];
    // P2P candidates replay history, but lobby ownership must be fresh.
    public bool IsReplaying { get; private set; }

    [StructLayout(LayoutKind.Sequential)]
    struct FileInformation {
        public uint attributes, creationLow, creationHigh, accessLow, accessHigh, writeLow, writeHigh;
        public uint volume, sizeHigh, sizeLow, links, indexHigh, indexLow;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInformation information);

    public SteamLogTail(long initialBytes = 8L * 1024 * 1024) {
        if (initialBytes <= 0) throw new ArgumentOutOfRangeException("initialBytes");
        this.initialBytes = initialBytes;
    }

    static string Identity(FileStream stream, string path) {
        FileInformation info;
        if (GetFileInformationByHandle(stream.SafeFileHandle, out info))
            return info.volume.ToString("x") + ":" + info.indexHigh.ToString("x") + ":" + info.indexLow.ToString("x");
        return "creation:" + File.GetCreationTimeUtc(path).Ticks.ToString();
    }

    bool AnchorMatches(FileStream stream) {
        if (anchor.Length == 0) return true;
        stream.Seek(offset - anchor.Length, SeekOrigin.Begin);
        for (int i = 0; i < anchor.Length; i++) if (stream.ReadByte() != anchor[i]) return false;
        return true;
    }

    void SaveAnchor(FileStream stream) {
        int count = (int)Math.Min(offset, AnchorBytes);
        anchor = new byte[count];
        stream.Seek(offset - count, SeekOrigin.Begin);
        int read = 0;
        while (read < count) {
            int n = stream.Read(anchor, read, count - read);
            if (n == 0) { anchor = new byte[0]; return; }
            read += n;
        }
    }

    void Consume(byte value, Action<string> onLine) {
        // A line that begins in replayed history stays historical even if its
        // final newline arrives in a later poll. Subsequent lines are fresh.
        pendingReplayed |= pollReplaying;
        if (value == 10) {
            if (!droppingLine) {
                int count = pending.Count;
                if (count > 0 && pending[count - 1] == 13) count--;
                IsReplaying = pendingReplayed;
                onLine(Encoding.UTF8.GetString(pending.ToArray(), 0, count));
            }
            pending.Clear();
            pendingReplayed = false;
            droppingLine = false;
        } else if (!droppingLine) {
            if (pending.Count >= MaxLineBytes) { pending.Clear(); droppingLine = true; }
            else pending.Add(value);
        }
    }

    // Returns false when the log is temporarily absent or locked. Partial
    // lines are retained until their newline arrives and never parsed twice.
    public bool Poll(string path, Action<string> onLine, Action onReset) {
        try {
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                string currentIdentity = Identity(stream, path);
                long length = stream.Length;
                bool reset = initialized && (currentIdentity != identity || length < offset || !AnchorMatches(stream));
                pollReplaying = !initialized || reset;
                if (!initialized || reset) {
                    if (reset) onReset();
                    pending.Clear();
                    pendingReplayed = false;
                    offset = Math.Max(0, length - initialBytes);
                    droppingLine = false;
                    if (offset > 0) {
                        stream.Seek(offset - 1, SeekOrigin.Begin);
                        droppingLine = stream.ReadByte() != 10;
                    }
                    identity = currentIdentity;
                    initialized = true;
                }
                stream.Seek(offset, SeekOrigin.Begin);
                byte[] buffer = new byte[16384];
                while (offset < length) {
                    int count = stream.Read(buffer, 0, (int)Math.Min(buffer.Length, length - offset));
                    if (count == 0) break;
                    for (int i = 0; i < count; i++) Consume(buffer[i], onLine);
                    offset += count;
                }
                SaveAnchor(stream);
                IsReplaying = false;
                return true;
            }
        } catch (FileNotFoundException) { return false; }
          catch (DirectoryNotFoundException) { return false; }
          catch (IOException) { return false; }
    }
}
