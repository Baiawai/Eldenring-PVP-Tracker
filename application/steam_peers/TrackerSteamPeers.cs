// Steam peer detection derived from SteamP2PInfo, Copyright (c) 2022 William Tremblay, MIT.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using SteamP2PInfo;
using System.Text;
using System.Threading;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using Steamworks;
class TrackerSteamPeers {
    static HashSet<ulong> registered = new HashSet<ulong>();
    static Dictionary<ulong,DateTime> candidates = new Dictionary<ulong,DateTime>();
    static readonly SteamLobbyOwners lobbyOwners = new SteamLobbyOwners();
    static readonly Queue<ulong> profileRequests = new Queue<ulong>();
    static readonly SteamAvatarRequests historicalAvatars = new SteamAvatarRequests();
    static readonly Queue<ulong> rejectedAvatars = new Queue<ulong>();
    static readonly object pingLifecycle = new object();
    static bool pingShutdown;
    static bool advancedPing;
    // Opt-in protocol for the local parent only. Never include these endpoint
    // records in a regular peer snapshot or enable them in the elevated reader.
    static volatile bool privateEndpointsEnabled;
    static string reportedEventThreadState;
    class AvatarState {
        public DateTime nextRequest = DateTime.MinValue;
        public DateTime nextCheck = DateTime.MinValue;
        public DateTime nextSend = DateTime.MinValue;
        public int lastHandle;
    }
    static readonly Dictionary<ulong, AvatarState> avatars = new Dictionary<ulong, AvatarState>();
    // The elevated reader supplies only ping metrics. Avatar payloads from it
    // are discarded by the parent; the ordinary reader owns all avatar data.
    internal static string SelectLiveAvatar(bool advanced, Func<string> readAvatar) {
        return advanced ? null : readAvatar();
    }
    internal static object PrivateLegacyEndpoint(ulong id, uint ipv4, ushort port, bool relay) {
        // Steam's relay endpoint can provide an estimate, as in the previous
        // reader. The parent must reject ambiguous shared endpoints.
        if (id == 0 || ipv4 == 0 || port == 0) return null;
        return new { id=id.ToString(), ipv4=ipv4, port=port };
    }
    internal static bool TryPrivateEndpointCommand(bool advanced, string line, out bool enabled) {
        enabled = false;
        if (advanced) return false;
        if (line == "private_endpoints_on") { enabled = true; return true; }
        return line == "private_endpoints_off";
    }
    static string AvatarUpdate(CSteamID sid, ulong id, DateTime now, bool force = false) {
        AvatarState state;
        if (!avatars.TryGetValue(id, out state)) {
            if (avatars.Count >= 128) {
                ulong oldest = avatars.OrderBy(entry => entry.Value.nextRequest).First().Key;
                avatars.Remove(oldest);
            }
            state = new AvatarState(); avatars[id] = state;
        }
        try {
            if (now >= state.nextRequest) {
                state.nextRequest = now.AddMinutes(5);
                TracePing("before_avatar_request");
                try { SteamFriends.RequestUserInformation(sid, false); }
                finally { TracePing("after_avatar_request"); }
            }
            if (!force && now < state.nextCheck) return null;
            int handle;
            TracePing("before_avatar_handle");
            try { handle = SteamFriends.GetMediumFriendAvatar(sid); }
            finally { TracePing("after_avatar_handle"); }
            if (!force) state.nextCheck = now.AddSeconds(handle < 0 ? 3 : 60);
            if (handle <= 0 || (!force && handle == state.lastHandle && now < state.nextSend)) return null;
            uint width, height;
            bool gotSize;
            TracePing("before_avatar_size");
            try { gotSize = SteamUtils.GetImageSize(handle, out width, out height); }
            finally { TracePing("after_avatar_size"); }
            if (!gotSize || width == 0 || height == 0 || width > 128 || height > 128) return null;
            byte[] rgba = new byte[checked((int)(width * height * 4))];
            bool gotImage;
            TracePing("before_avatar_pixels");
            try { gotImage = SteamUtils.GetImageRGBA(handle, rgba, rgba.Length); }
            finally { TracePing("after_avatar_pixels"); }
            if (!gotImage) return null;
            // Steam supplies RGBA and GDI+ expects BGRA.
            for (int i = 0; i < rgba.Length; i += 4) { byte red = rgba[i]; rgba[i] = rgba[i + 2]; rgba[i + 2] = red; }
            TracePing("before_avatar_encode");
            try { using (var image = new Bitmap((int)width, (int)height, PixelFormat.Format32bppArgb)) {
                BitmapData bits = image.LockBits(new Rectangle(0, 0, (int)width, (int)height), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
                try { for (int y = 0; y < (int)height; y++) Marshal.Copy(rgba, y * (int)width * 4, IntPtr.Add(bits.Scan0, y * bits.Stride), (int)width * 4); }
                finally { image.UnlockBits(bits); }
                using (var stream = new MemoryStream()) {
                    image.Save(stream, ImageFormat.Png);
                    // Historical requests must not consume a live peer's
                    // pending avatar update.
                    if (!force) { state.lastHandle = handle; state.nextSend = now.AddMinutes(30); }
                    else state.nextCheck = DateTime.MinValue;
                    return Convert.ToBase64String(stream.ToArray());
                }
            } } finally { TracePing("after_avatar_encode"); }
        } catch (Exception) { state.nextCheck = now.AddSeconds(60); return null; }
    }
    static void Emit(object value) { Console.WriteLine(TrackerJson.Serialize(value)); Console.Out.Flush(); }
    // Fine-grained checkpoints are opt-in for isolated investigations. Each
    // call flushes the same pipe as peer updates and can otherwise stall the
    // helper if its reader falls behind. Normal and Store builds omit every
    // call at compile time; fixed failure diagnostics remain available.
    [Conditional("PING_DIAGNOSTICS")]
    static void TracePing(string stage) {
        // Fixed checkpoints only; never send player IDs, paths, or addresses.
        // A broken diagnostic pipe must not prevent the cleanup path.
        if (!advancedPing) return;
        try {
            // Read the event thread's atomic state here, on the main thread.
            // The ETW callback thread never writes to the shared pipe.
            string eventState = ETWPingMonitor.EventThreadState;
            if (eventState != null && eventState != reportedEventThreadState) {
                Emit(new { type="ping_event_thread", state=eventState });
                reportedEventThreadState = eventState;
            }
            Emit(new { type="ping_progress", stage=stage });
        } catch (Exception) { }
    }
    static void UnregisterPing(ulong netId) {
        TracePing("before_etw_unregister");
        try { ETWPingMonitor.Unregister(netId); }
        finally { TracePing("after_etw_unregister"); }
    }
    // GetProcessesByName creates a Process object for every matching process.
    // Release every object on each polling iteration, including when one
    // disposal fails, while retaining the original presence-only decision.
    internal static bool HasGameProcessAndDispose(Process[] processes) {
        bool found = processes.Length != 0;
        foreach (Process process in processes) {
            try { if (process != null) process.Dispose(); }
            catch (Exception) { }
        }
        return found;
    }
    static void ShutdownElevated() {
        // The parent can close the pipe while SteamAPI.Init is blocked. This
        // independent reader releases ETW without waiting for the main loop.
        lock (pingLifecycle) {
            pingShutdown = true;
            try { ETWPingMonitor.Stop(); } catch (Exception) { }
        }
        Environment.Exit(0);
    }
    static void Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        if (args.Length < 2 || args.Length > 4) { Emit(new { status="log_missing" }); return; }
        bool advanced = args.Length >= 3;
        advancedPing = advanced;
        if (advanced) {
            NativeSteamPipes pipes = null;
            try {
                pipes = NativeSteamPipes.Connect(args[2], 15000);
                Console.SetOut(pipes.DataWriter);
                Console.SetIn(pipes.CommandReader);
            } catch (Exception) {
                try { if (pipes != null) pipes.Dispose(); } catch (Exception) { }
                return;
            }
        }
        var inputThread = new Thread(() => SteamPeerCommandLoop.Run(Console.In, line => {
            ulong requested;
            bool enableEndpoints;
            if (TryPrivateEndpointCommand(advanced, line, out enableEndpoints)) {
                privateEndpointsEnabled = enableEndpoints;
            } else if (SteamAvatarRequests.TryParseCommand(line, out requested) && new CSteamID(requested).BIndividualAccount()) {
                if (!historicalAvatars.Enqueue(requested)) lock (rejectedAvatars) {
                    if (rejectedAvatars.Count < 32) rejectedAvatars.Enqueue(requested);
                }
            } else if (UInt64.TryParse(line, out requested)) lock (profileRequests) { profileRequests.Enqueue(requested); }
        }, ShutdownElevated, advanced));
        inputThread.IsBackground = true;
        inputThread.Start();
        Environment.SetEnvironmentVariable("SteamAppId", "1245620");
        try {
            using (var parent = Process.GetProcessById(Int32.Parse(args[1]))) {
                bool firstGame = true;
                while (!parent.HasExited) {
                    if (advanced) {
                        lock (pingLifecycle) {
                            if (pingShutdown) return;
                            try { TracePing("before_etw"); ETWPingMonitor.Start(); TracePing("after_etw"); }
                            catch (Exception error) {
                                Emit(new { type="ping_diagnostic", stage="etw_start", code=unchecked((uint)error.HResult) });
                                return;
                            }
                        }
                    }
                    if (!TrackGame(parent, args, advanced, firstGame)) return;
                    if (advanced) {
                        lock (pingLifecycle) { ETWPingMonitor.Stop(); }
                        registered.Clear();
                        candidates.Clear();
                        lobbyOwners.Clear();
                        reportedEventThreadState = null;
                    }
                    Emit(new { status="game_closed" });
                    if (!advanced) return;
                    // Steam must be shut down before waiting, otherwise the
                    // helper can keep the game marked as running in Steam.
                    firstGame = false;
                    while (!parent.WaitForExit(2000)) {
                        if (HasGameProcessAndDispose(Process.GetProcessesByName("eldenring"))) break;
                        Emit(new { status="game_closed" });
                    }
                }
            }
        } catch (Exception) { try { Emit(new { status="helper_error" }); } catch (Exception) { } }
        finally {
            lock (pingLifecycle) {
                if (ETWPingMonitor.Running) ETWPingMonitor.Stop();
            }
        }
    }

    static bool TrackGame(Process parent, string[] args, bool advanced, bool firstGame) {
        string pingMode = advanced ? "active" : "admin_required";
        TracePing("before_steam_init");
        bool steamReady = SteamAPI.Init();
        TracePing("after_steam_init");
        if (!steamReady) { Emit(new { status="steam_unavailable" }); return false; }
        try {
            Emit(new { status="waiting_log" });
            var seedCandidates = new List<ulong>();
            if (firstGame && args.Length == 4) {
                foreach (string token in args[3].Split(',')) {
                    ulong seed;
                    if (UInt64.TryParse(token, out seed) && seed >= 0x0110000100000000UL) seedCandidates.Add(seed);
                }
            }
            var logTail = new SteamLogTail();
            DateTime started = DateTime.Now;
            while (true) {
                TracePing("before_loop_condition");
                if (parent.HasExited || !HasGameProcessAndDispose(Process.GetProcessesByName("eldenring"))) break;
                TracePing("after_loop_condition");
                TracePing("before_callbacks");
                SteamAPI.RunCallbacks();
                TracePing("after_callbacks");
                TracePing("before_avatars");
                if (!advanced) {
                    lock (rejectedAvatars) {
                        while (rejectedAvatars.Count > 0)
                            Emit(new { type="avatar", id=rejectedAvatars.Dequeue().ToString(), state="unavailable" });
                    }
                    historicalAvatars.Tick(DateTime.UtcNow,
                        id => AvatarUpdate(new CSteamID(id), id, DateTime.UtcNow, true),
                        (id, image) => {
                            if (image == null) {
                                bool loggedOn = false;
                                try { loggedOn = SteamUser.BLoggedOn(); } catch (Exception) { }
                                Emit(new { type="avatar", id=id.ToString(), state=SteamAvatarRequests.MissingImageState(loggedOn) });
                            }
                            else Emit(new { type="avatar", id=id.ToString(), state="ready", avatar_png=image });
                        });
                }
                lock (profileRequests) {
                    while (profileRequests.Count > 0) {
                        ulong id = profileRequests.Dequeue();
                        var requested = new CSteamID(id);
                        if (requested.BIndividualAccount()) { try { SteamFriends.ActivateGameOverlayToUser("steamid", requested); } catch (Exception) { } }
                    }
                }
                TracePing("after_avatars");
                TracePing("before_chat");
                SteamFriends.SendClanChatMessage(new CSteamID(0), "");
                TracePing("after_chat");
                TracePing("before_log");
                if (!logTail.Poll(args[0], line => {
                        DateTime observed = DateTime.UtcNow;
                        SteamLogEvents.ProcessLine(line, candidates, observed);
                        if (!logTail.IsReplaying) lobbyOwners.ProcessLine(line, observed);
                    }, () => { candidates.Clear(); lobbyOwners.Clear(); })) {
                    lobbyOwners.Clear();
                    foreach (ulong netId in registered) UnregisterPing(netId);
                    registered.Clear();
                    Emit(new { status="waiting_log" });
                    if (!advanced && privateEndpointsEnabled)
                        Emit(new { type="private_endpoints", peers=new object[0] });
                    Thread.Sleep(2000); continue;
                }
                TracePing("after_log");
                // Seeds came from the just-running helper. Replay of older log
                // events must not erase them before Steam can verify them.
                foreach (ulong seed in seedCandidates) candidates[seed] = DateTime.UtcNow;
                seedCandidates.Clear();
                var peers = new List<object>();
                var privateEndpoints = new List<object>();
#if PING_FLIGHT_DIAGNOSTIC
                int diagModern = 0, diagModernPing = 0, diagLegacy = 0, diagLegacyEndpoint = 0, diagLegacyRelay = 0;
                int diagModernLegacy = 0, diagModernLegacyEndpoint = 0, diagModernLegacyRelay = 0;
#endif
                DateTime ownerSnapshotAt = DateTime.UtcNow;
                ulong lobbyOwner = lobbyOwners.Owner(ownerSnapshotAt);
                double? lobbyOwnerSeenAt = lobbyOwners.SeenAt(ownerSnapshotAt);
                if (lobbyOwner == 0) {
                    lobbyOwner = lobbyOwners.RetainedOwner(ownerSnapshotAt);
                    lobbyOwnerSeenAt = lobbyOwners.RetainedSeenAt(ownerSnapshotAt);
                }
                // Only publish the comparison, never the local SteamID itself.
                bool? lobbyOwnerIsLocal = null;
                if (lobbyOwner != 0) {
                    try {
                        if (SteamUser.BLoggedOn()) {
                            CSteamID local = SteamUser.GetSteamID();
                            if (local.BIndividualAccount() && local.m_SteamID != 0)
                                lobbyOwnerIsLocal = local.m_SteamID == lobbyOwner;
                        }
                    } catch (Exception) { }
                }
                // Stop retaining ping samples once an endpoint is no longer
                // connected: a later session may reuse the same IP and port.
                TracePing("before_peers");
                var activeNetIds = new HashSet<ulong>();
                foreach (var id in candidates.Keys.ToList()) {
                    var sid = new CSteamID(id);
                    var identity = new SteamNetworkingIdentity(); identity.SetSteamID(sid);
                    SteamNetConnectionInfo_t info; SteamNetConnectionRealTimeStatus_t realtime;
                    bool connected = false;
                    bool established = false;
                    realtime = new SteamNetConnectionRealTimeStatus_t();
                    TracePing("before_network_messages");
                    try {
                        var state = SteamNetworkingMessages.GetSessionConnectionInfo(ref identity, out info, out realtime);
                        connected = state == ESteamNetworkingConnectionState.k_ESteamNetworkingConnectionState_Connected || state == ESteamNetworkingConnectionState.k_ESteamNetworkingConnectionState_Connecting;
                        established = state == ESteamNetworkingConnectionState.k_ESteamNetworkingConnectionState_Connected;
                    } catch (Exception) { } finally { TracePing("after_network_messages"); }
                    P2PSessionState_t legacy = new P2PSessionState_t();
                    bool old = false;
                    if (!connected) {
                        TracePing("before_network_legacy");
                        try { old = SteamNetworking.GetP2PSessionState(sid, out legacy) && legacy.m_eP2PSessionError == 0 && (legacy.m_bConnecting != 0 || legacy.m_bConnectionActive != 0); }
                        catch (Exception) { } finally { TracePing("after_network_legacy"); }
                    }
                    if (connected || old) {
                        candidates[id] = DateTime.UtcNow;
                        // The tracker publishes at most 16 peers. Do not mark
                        // avatars for other peers as sent: they may move into
                        // the visible set on the very next update.
                        if (peers.Count >= 16) continue;
#if PING_FLIGHT_DIAGNOSTIC
                        if (connected) {
                            diagModern++;
                            if (realtime.m_nPing >= 0) diagModernPing++;
                            // Diagnostic-only query: never use this additional
                            // state to change the live peer or ping decision.
                            try {
                                P2PSessionState_t diagnosticLegacy;
                                if (SteamNetworking.GetP2PSessionState(sid, out diagnosticLegacy) &&
                                    diagnosticLegacy.m_eP2PSessionError == 0 &&
                                    (diagnosticLegacy.m_bConnecting != 0 || diagnosticLegacy.m_bConnectionActive != 0)) {
                                    diagModernLegacy++;
                                    if (diagnosticLegacy.m_nRemoteIP != 0 && diagnosticLegacy.m_nRemotePort != 0) diagModernLegacyEndpoint++;
                                    if (diagnosticLegacy.m_bUsingRelay != 0) diagModernLegacyRelay++;
                                }
                            } catch (Exception) { }
                        } else if (old) {
                            diagLegacy++;
                            if (legacy.m_nRemoteIP != 0 && legacy.m_nRemotePort != 0) diagLegacyEndpoint++;
                            if (legacy.m_bUsingRelay != 0) diagLegacyRelay++;
                        }
#endif
                        string name;
                        TracePing("before_persona");
                        try { name = SteamFriends.GetFriendPersonaName(sid); }
                        finally { TracePing("after_persona"); }
                        bool? steamFriend = null;
                        TracePing("before_relationship");
                        try {
                            if (SteamUser.BLoggedOn())
                                steamFriend = SteamFriends.GetFriendRelationship(sid) == EFriendRelationship.k_EFriendRelationshipFriend;
                        } catch (Exception) { /* An unavailable relationship is not a negative result. */ }
                        finally { TracePing("after_relationship"); }
                        // A connecting session can still have zero-initialized statistics.
                        int? ping = established && realtime.m_nPing >= 0 ? (int?)realtime.m_nPing : null;
                        int? pingSample = null;
                        double? averagePing = null, jitter = null, quality = null, remoteQuality = null;
                        if (established && !Single.IsNaN(realtime.m_flConnectionQualityLocal) &&
                            realtime.m_flConnectionQualityLocal >= 0 && realtime.m_flConnectionQualityLocal <= 1)
                            quality = realtime.m_flConnectionQualityLocal;
                        if (established && realtime.m_flConnectionQualityRemote >= 0 &&
                            realtime.m_flConnectionQualityRemote <= 1)
                            remoteQuality = realtime.m_flConnectionQualityRemote;
                        string address = null;
                        if (old && legacy.m_nRemoteIP != 0) address = new IPAddress(BitConverter.GetBytes(legacy.m_nRemoteIP).Reverse().ToArray()).ToString();
                        if (!advanced && privateEndpointsEnabled && old) {
                            object endpoint = PrivateLegacyEndpoint(id, legacy.m_nRemoteIP, legacy.m_nRemotePort, legacy.m_bUsingRelay != 0);
                            if (endpoint != null) privateEndpoints.Add(endpoint);
                        }
                        if (old && pingMode == "active" && legacy.m_nRemoteIP != 0 && legacy.m_nRemotePort != 0) {
                            byte[] ip = BitConverter.GetBytes(legacy.m_nRemoteIP).Reverse().ToArray();
                            ulong netId = (ulong)legacy.m_nRemotePort << 32 | BitConverter.ToUInt32(ip, 0);
                            activeNetIds.Add(netId);
                            if (registered.Add(netId)) {
                                TracePing("before_etw_register");
                                try { ETWPingMonitor.Register(netId); }
                                finally { TracePing("after_etw_register"); }
                            }
                            double measured;
                            int sample;
                            TracePing("before_etw_get_ping");
                            try { measured = ETWPingMonitor.GetPing(netId, out sample); }
                            finally { TracePing("after_etw_get_ping"); }
                            if (measured >= 0 && measured < 60000) {
                                ping = (int)Math.Round(measured);
                                pingSample = sample;
                            }
                            double average, spread;
                            bool gotStatistics;
                            TracePing("before_etw_statistics");
                            try { gotStatistics = ETWPingMonitor.TryGetStatistics(netId, out average, out spread); }
                            finally { TracePing("after_etw_statistics"); }
                            if (gotStatistics) {
                                averagePing = Math.Round(average, 1);
                                jitter = Math.Round(spread, 1);
                            }
                        }
                        string avatarPng;
                        TracePing("before_avatar");
                        try { avatarPng = SelectLiveAvatar(advanced, () => AvatarUpdate(sid, id, DateTime.UtcNow)); }
                        finally { TracePing("after_avatar"); }
                        peers.Add(new { id=id.ToString(), name=String.IsNullOrWhiteSpace(name) ? id.ToString() : name, ping=ping,
                            ping_sample=pingSample, average_ping=averagePing, jitter=jitter, quality=quality,
                            remote_quality=remoteQuality, avatar_png=avatarPng, steam_friend=steamFriend,
                            ip=address, relay=old && legacy.m_bUsingRelay != 0, lobby_owner=(lobbyOwner != 0 && lobbyOwner == id) });
                    } else if ((DateTime.UtcNow - candidates[id]).TotalSeconds > 5) candidates.Remove(id);
                }
                foreach (ulong netId in registered.Except(activeNetIds).ToList()) {
                    UnregisterPing(netId);
                    registered.Remove(netId);
                }
                TracePing("after_peers");
                TracePing("before_emit");
                bool logging = File.GetLastWriteTime(args[0]) >= started.AddSeconds(-2);
                Emit(new { status=(logging || peers.Count > 0) ? "active" : "waiting_log", ping_mode=pingMode,
                            lobby_owner_observed=(lobbyOwner != 0), lobby_owner_seen_at=lobbyOwnerSeenAt,
                            lobby_owner_is_local=lobbyOwnerIsLocal,
                            lobby_owner_revision=(lobbyOwner != 0 ? (long?)lobbyOwners.Revision : null),
                            lobby_owner_departed_revision=lobbyOwners.DepartedRevision(ownerSnapshotAt),
                            lobby_owner_departed_at=lobbyOwners.DepartedAt(ownerSnapshotAt),
                            lobby_owner_expired_revision=lobbyOwners.ExpiredRevision(ownerSnapshotAt),
                            lobby_owner_expired_at=lobbyOwners.ExpiredAt(ownerSnapshotAt),
                            peers=peers });
                if (!advanced && privateEndpointsEnabled) {
#if PING_FLIGHT_DIAGNOSTIC
                    Emit(new { type="private_endpoints", peers=privateEndpoints, steam_counts=new {
                        modern=diagModern, modern_ping=diagModernPing, legacy=diagLegacy,
                        legacy_endpoint=diagLegacyEndpoint, legacy_relay=diagLegacyRelay,
                        modern_legacy=diagModernLegacy, modern_legacy_endpoint=diagModernLegacyEndpoint,
                        modern_legacy_relay=diagModernLegacyRelay },
                        diagnostic_build="TRACKER_PING_FLIGHT_STEAM_V1" });
#else
                    Emit(new { type="private_endpoints", peers=privateEndpoints });
#endif
                }
                TracePing("after_emit");
                Thread.Sleep(1000);
            }
            return true;
        } finally {
            TracePing("before_shutdown"); SteamAPI.Shutdown(); TracePing("after_shutdown");
        }
    }
}

