using System;

static class SteamPingAvatarSelectionHarness {
    static int Main() {
        int calls = 0;
        Func<string> load = () => { calls++; return "avatar"; };
        if (TrackerSteamPeers.SelectLiveAvatar(true, load) != null || calls != 0) return 1;
        if (TrackerSteamPeers.SelectLiveAvatar(false, load) != "avatar" || calls != 1) return 2;
        return 0;
    }
}
