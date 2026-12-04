using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

internal static class LobbyOwnerHarness {
    const ulong UserBase = 0x0110000100000000UL;
    const ulong LobbyBase = 0x0184000000000000UL;
    static DateTime At = new DateTime(2026, 12, 3, 10, 0, 0, DateTimeKind.Utc);
    static string Owner(int lobby, int user) {
        return "eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner( [L:1:" + lobby + "] ) = [U:1:" + user + "]\n";
    }
    static void Check(bool success, string message) { if (!success) throw new Exception(message); }
    static void Parse() {
        var state = new SteamLobbyOwners();
        state.ProcessLine("other.exe > IClientMatchmaking::GetLobbyOwner([L:1:1]) = [U:1:123]", At);
        Check(state.Owner(At) == 0, "ignore unrelated process");
        state.ProcessLine(Owner(1, 123), At);
        Check(state.Owner(At) == UserBase + 123, "extract exact owner");
        long firstRevision = state.Revision;
        state.ProcessLine(Owner(1, 123), At.AddSeconds(1));
        Check(state.Revision == firstRevision, "refresh of same lobby and owner keeps revision");
        state.ProcessLine(Owner(1, 456), At);
        Check(state.Owner(At) == UserBase + 456, "replace changed owner of same lobby");
        Check(state.Revision > firstRevision, "owner change advances revision");
        state.ProcessLine(Owner(2, 789), At);
        Check(state.Owner(At) == 0, "multiple lobbies are ambiguous");
        state.ProcessLine("eldenring.exe > IClientMatchmaking::LeaveLobby([L:1:2])", At);
        Check(state.Owner(At) == 0, "leaving a lobby clears observations");
        long afterLeave = state.Revision;
        state.ProcessLine(Owner(3, 456), At);
        Check(state.Revision > afterLeave, "new lobby advances revision even when owner is reused");
        long departedRevision = state.Revision;
        var candidates = new Dictionary<ulong, DateTime>();
        SteamLogEvents.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:456])", candidates, At);
        Check(candidates.ContainsKey(UserBase + 456), "authenticated peer becomes a candidate");
        SteamLogEvents.ProcessLine("eldenring.exe > IClientUser::EndAuthSession([U:1:456])", candidates, At);
        state.ProcessLine("eldenring.exe > IClientUser::EndAuthSession([U:1:456])", At);
        Check(!candidates.ContainsKey(UserBase + 456), "owner departure removes the live candidate before snapshot");
        Check(state.Owner(At) == 0, "owner disconnect clears identity");
        Check(state.DepartedRevision(At) == departedRevision && state.DepartedAt(At).HasValue,
              "explicit owner departure retains only its previous generation");
        state.ProcessLine("eldenring.exe > IClientMatchmaking::LeaveLobby([L:1:3])", At);
        Check(state.DepartedRevision(At) == departedRevision, "ordinary lobby leave preserves a proven departure");
        Check(state.DepartedRevision(At.AddSeconds(121)) == departedRevision,
              "authenticated departure remains known during a long fight");
        Check(state.DepartedRevision(At.AddSeconds(86401)) == null, "departure evidence has a bounded lifetime");
        SteamLogEvents.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:456])", candidates, At);
        state.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:456])", At);
        Check(candidates.ContainsKey(UserBase + 456), "a later live candidate is a new authentication");
        Check(state.DepartedRevision(At) == null, "new authentication invalidates a prior departure marker");
        state.ProcessLine(Owner(4, 321), At);
        Check(state.DepartedRevision(At) == null, "a new owner clears the departure evidence");
        Check(state.Owner(At.AddSeconds(121)) == 0, "old owner expires");
        state.ProcessLine(Owner(4, 321), At);
        Check(state.Owner(At.AddSeconds(-1)) == 0, "clock rollback invalidates owner");
        state.ProcessLine("eldenring.exe > IClientMatchmaking::GetLobbyOwner(" + (LobbyBase + 33) + ") = " + (UserBase + 123), At);
        Check(state.Owner(At) == UserBase + 123, "support decimal identifiers");
        state.ProcessLine("eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:3]) = 0", At);
        Check(state.Owner(At) == 0, "invalid return clears former owner");
        state.ProcessLine(Owner(4, 321), At);
        state.ProcessLine("eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:4]) = [U:1:4294967296]", At);
        Check(state.Owner(At) == 0, "out of range value clears former owner");
        state.ProcessLine(Owner(4, 321), At);
        state.ProcessLine(Owner(5, 654), At);
        state.ProcessLine("eldenring.exe > IClientUser::EndAuthSession([U:1:321])", At);
        Check(state.DepartedRevision(At) == null, "ambiguous lobbies cannot identify a departure");
    }
    static void Timestamp() {
        var state = new SteamLobbyOwners();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        var reauthenticated = new SteamLobbyOwners();
        reauthenticated.ProcessLine(Owner(9, 123), At);
        reauthenticated.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:123])", At.AddSeconds(1));
        Check(reauthenticated.Owner(At.AddSeconds(1)) == UserBase + 123,
              "a repeated begin authentication does not imply the owner left");
        var malformedDeparture = new SteamLobbyOwners();
        malformedDeparture.ProcessLine(Owner(9, 123), At);
        malformedDeparture.Owner(At.AddSeconds(121));
        malformedDeparture.ProcessLine("eldenring.exe > IClientUser::EndAuthSession(invalid)", At.AddSeconds(122));
        Check(malformedDeparture.RetainedOwner(At.AddSeconds(122)) == 0,
              "an unidentifiable departure invalidates the retained witness");
        Check(state.SeenAt(At) == null, "missing owner has no timestamp");
        state.ProcessLine(Owner(1, 123), At);
        Check(state.SeenAt(At) == (At - epoch).TotalSeconds, "timestamp records actual observation");
        DateTime later = At.AddSeconds(3);
        state.ProcessLine(Owner(1, 456), later);
        Check(state.Owner(later) == UserBase + 456 && state.SeenAt(later) == (later - epoch).TotalSeconds,
              "new owner has its own observation time");
        state.ProcessLine(Owner(2, 789), later);
        Check(state.SeenAt(later) == null, "ambiguous owner has no timestamp");
        state.Clear();
        state.ProcessLine(Owner(3, 456), At);
        Check(state.SeenAt(At.AddSeconds(121)) == null, "expired owner has no timestamp");
        Check(state.ExpiredRevision(At.AddSeconds(121)).HasValue && state.ExpiredAt(At.AddSeconds(121)).HasValue,
              "age expiry emits a typed previous-generation marker");
        long expiredRevision = state.ExpiredRevision(At.AddSeconds(121)).Value;
        state.ProcessLine("eldenring.exe > IClientUser::EndAuthSession([U:1:456])", At.AddSeconds(122));
        Check(state.ExpiredRevision(At.AddSeconds(122)) == null &&
              state.DepartedRevision(At.AddSeconds(122)) == expiredRevision && state.Revision > expiredRevision,
              "expired owner can still be recognized locally on authenticated departure");
        state.ProcessLine(Owner(4, 321), At);
        Check(state.Owner(At.AddSeconds(121)) == 0 && state.ExpiredRevision(At.AddSeconds(121)).HasValue,
              "single owner produces an expiry marker");
        long stableRevision = state.ExpiredRevision(At.AddSeconds(121)).Value;
        Check(state.Revision == stableRevision, "age expiry alone does not create a new logical lobby generation");
        state.ProcessLine(Owner(4, 321), At.AddSeconds(122));
        Check(state.Owner(At.AddSeconds(122)) == UserBase + 321 && state.Revision == stableRevision,
              "same lobby and owner after expiry keep their prior logical generation");
        state.Clear();
        state.ProcessLine(Owner(4, 321), At);
        state.Owner(At.AddSeconds(121));
        state.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:321])", At.AddSeconds(122));
        Check(state.RetainedOwner(At.AddSeconds(122)) == UserBase + 321,
              "a repeated begin authentication preserves the retained owner without a departure");
        state.ProcessLine(Owner(4, 321), At);
        state.Owner(At.AddSeconds(121));
        state.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:654])", At.AddSeconds(122));
        state.ProcessLine("eldenring.exe > IClientUser::EndAuthSession([U:1:654])", At.AddSeconds(122));
        Check(state.ExpiredRevision(At.AddSeconds(122)).HasValue &&
              state.RetainedOwner(At.AddHours(3)) == UserBase + 321 &&
              state.RetainedSeenAt(At.AddHours(3)) == (At - epoch).TotalSeconds &&
              state.RetainedOwner(At.AddHours(48)) == UserBase + 321,
              "another peer joining or leaving preserves the owner's original witness");
        state.ProcessLine(Owner(4, 321), At);
        state.Owner(At.AddSeconds(121));
        state.ProcessLine("eldenring.exe > IClientMatchmaking::LeaveLobby([L:1:4])", At.AddSeconds(122));
        Check(state.ExpiredRevision(At.AddSeconds(122)) == null && state.RetainedOwner(At.AddSeconds(122)) == 0,
              "lobby leave invalidates retained proof");
        state.ProcessLine(Owner(4, 321), At);
        state.Owner(At.AddSeconds(121));
        long oldGeneration = state.Revision;
        state.ProcessLine(Owner(5, 321), At.AddSeconds(122));
        Check(state.ExpiredRevision(At.AddSeconds(122)) == null && state.Owner(At.AddSeconds(122)) == UserBase + 321 &&
              state.Revision > oldGeneration,
              "same owner in a different lobby is a new observation, not an expiry continuation");
        state.Clear();
        state.ProcessLine(Owner(4, 321), At);
        state.Owner(At.AddSeconds(121));
        state.ProcessLine(Owner(4, 654), At.AddSeconds(122));
        state.ProcessLine(Owner(4, 321), At.AddSeconds(122));
        Check(state.ExpiredRevision(At.AddSeconds(122)) == null && state.Owner(At.AddSeconds(122)) == UserBase + 321,
              "owner changes and returns between snapshots do not preserve expiry proof");
        state.Clear();
        state.ProcessLine(Owner(4, 321), At);
        state.Owner(At.AddSeconds(121));
        state.ProcessLine("eldenring.exe > IClientUser::EndAuthSession([U:1:321])", At.AddSeconds(122));
        state.ProcessLine("eldenring.exe > IClientUser::BeginAuthSession([U:1:321])", At.AddSeconds(122));
        state.ProcessLine(Owner(4, 321), At.AddSeconds(122));
        Check(state.DepartedRevision(At.AddSeconds(122)) == null && state.ExpiredRevision(At.AddSeconds(122)) == null,
              "reauthentication between snapshots invalidates both typed markers");
    }
    static void Replay(string path) {
        var tail = new SteamLogTail(); var state = new SteamLobbyOwners();
        Action<string> line = value => { if (!tail.IsReplaying) state.ProcessLine(value, At); };
        File.WriteAllText(path, Owner(1, 11));
        Check(tail.Poll(path, line, state.Clear), "initial read");
        Check(state.Owner(At) == 0, "initial old history is not live");
        File.AppendAllText(path, Owner(2, 22));
        Check(tail.Poll(path, line, state.Clear), "fresh read");
        Check(state.Owner(At) == UserBase + 22, "new line is live");
        File.AppendAllText(path, "eldenring.exe > IClientUser::EndAuthSession([U:1:22])\n");
        Check(tail.Poll(path, line, state.Clear), "owner departure read");
        Check(state.DepartedRevision(At).HasValue, "owner departure is observed before rotation");
        File.Move(path, path + ".old");
        File.WriteAllText(path, Owner(3, 33));
        Check(tail.Poll(path, line, state.Clear), "rotation read");
        Check(state.Owner(At) == 0, "rotation invalidates state and does not replay owner");
        Check(state.DepartedRevision(At) == null, "rotation invalidates the departure marker");
        File.AppendAllText(path, Owner(4, 44));
        Check(tail.Poll(path, line, state.Clear), "fresh line following rotation");
        Check(state.Owner(At) == UserBase + 44, "fresh line after rotation is live");
        string partialPath = path + ".partial";
        var partialTail = new SteamLogTail(); var partialState = new SteamLobbyOwners();
        Action<string> partial = value => { if (!partialTail.IsReplaying) partialState.ProcessLine(value, At); };
        string historical = Owner(5, 55);
        File.WriteAllText(partialPath, historical.Substring(0, historical.Length - 3));
        Check(partialTail.Poll(partialPath, partial, partialState.Clear), "partial replay read");
        File.AppendAllText(partialPath, historical.Substring(historical.Length - 3));
        Check(partialTail.Poll(partialPath, partial, partialState.Clear), "partial replay completed");
        Check(partialState.Owner(At) == 0, "completed historical partial line remains historical");
        File.AppendAllText(partialPath, Owner(6, 66));
        Check(partialTail.Poll(partialPath, partial, partialState.Clear), "subsequent fresh read");
        Check(partialState.Owner(At) == UserBase + 66, "fresh line after partial replay is live");
    }
    public static int Main(string[] args) {
        try {
            if (args[0] == "parse") Parse();
            else if (args[0] == "timestamp") Timestamp();
            else if (args[0] == "replay") Replay(args[1]);
            else throw new ArgumentException("unknown scenario");
            return 0;
        } catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
}
