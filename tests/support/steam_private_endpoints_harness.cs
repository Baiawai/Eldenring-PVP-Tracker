using System;

static class SteamPrivateEndpointsHarness {
    static int Main() {
        bool enabled;
        if (!TrackerSteamPeers.TryPrivateEndpointCommand(false, "private_endpoints_on", out enabled) || !enabled) return 1;
        if (!TrackerSteamPeers.TryPrivateEndpointCommand(false, "private_endpoints_off", out enabled) || enabled) return 2;
        if (TrackerSteamPeers.TryPrivateEndpointCommand(true, "private_endpoints_on", out enabled)) return 3;
        if (TrackerSteamPeers.TryPrivateEndpointCommand(false, "private_endpoints_on_extra", out enabled)) return 4;
        if (TrackerSteamPeers.PrivateLegacyEndpoint(1, 0, 1234, false) != null) return 5;
        if (TrackerSteamPeers.PrivateLegacyEndpoint(1, 0x01020304, 0, false) != null) return 6;
        if (TrackerSteamPeers.PrivateLegacyEndpoint(1, 0x01020304, 1234, true) == null) return 7;
        if (TrackerSteamPeers.PrivateLegacyEndpoint(0, 0x01020304, 1234, false) != null) return 8;
        object record = TrackerSteamPeers.PrivateLegacyEndpoint(76561197960265729UL, 0x01020304, 65535, false);
        string json = TrackerJson.Serialize(new { type="private_endpoints", peers=new object[] { record } });
        if (json != "{\"type\":\"private_endpoints\",\"peers\":[{\"id\":\"76561197960265729\",\"ipv4\":16909060,\"port\":65535}]}") return 9;
        return 0;
    }
}
