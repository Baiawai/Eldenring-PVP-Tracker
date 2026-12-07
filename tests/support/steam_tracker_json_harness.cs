using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

static class TrackerJsonHarness {
    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo("fr-FR");
        string mode = args.Length == 1 ? args[0] : "";
        try {
            if (mode == "snapshot") {
                var peers = new List<object> {
                    new { id="76561190000000001", name="Éléanore \"\\\n\t\u0001 👾", ping=(int?)42,
                        average_ping=(double?)12.5, jitter=(double?)0.25, quality=(double?)0.875,
                        avatar_png=(string)null, steam_friend=(bool?)true, ip=(string)null,
                        relay=false, lobby_owner=true },
                    new { id="2", name="Same", ping=(int?)null, average_ping=(double?)null,
                        jitter=(double?)null, quality=(double?)null, avatar_png="abc/=+", steam_friend=(bool?)null,
                        ip="127.0.0.1", relay=true, lobby_owner=false }
                };
                Console.Write(TrackerJson.Serialize(new { status="active", ping_mode="active",
                    lobby_owner_observed=true, lobby_owner_seen_at=(double?)173.25, lobby_owner_is_local=(bool?)false,
                    lobby_owner_revision=(long?)9223372036854775807L, lobby_owner_departed_revision=(long?)null,
                    lobby_owner_departed_at=(double?)null, lobby_owner_expired_revision=(long?)null,
                    lobby_owner_expired_at=(double?)null, peers=peers }));
            } else if (mode == "avatar") {
                Console.Write(TrackerJson.Serialize(new { type="avatar", id="1", state="ready", avatar_png=new String('A', 100000) }));
            } else if (mode == "diagnostic") {
                Console.Write(TrackerJson.Serialize(new { type="ping_diagnostic", stage="etw_start", code=(uint)0xFFFFFFFF }));
            } else if (mode == "surrogates") {
                Console.Write(TrackerJson.Serialize(new { text="\ud800x\udc00\ud83d\udc7e" }));
            } else if (mode == "unsupported") {
                TrackerJson.Serialize(new object()); return 3;
            } else if (mode == "dictionary") {
                TrackerJson.Serialize(new Dictionary<string, object> { { "value", 1 } }); return 3;
            } else if (mode == "enum") {
                TrackerJson.Serialize(new { value=DayOfWeek.Sunday }); return 3;
            } else if (mode == "nan") {
                TrackerJson.Serialize(new { value=Double.NaN }); return 3;
            } else if (mode == "infinity") {
                TrackerJson.Serialize(new { value=Double.PositiveInfinity }); return 3;
            } else if (mode == "cycle") {
                var cycle = new List<object>(); cycle.Add(cycle); TrackerJson.Serialize(cycle); return 3;
            } else return 2;
        } catch (InvalidOperationException) {
            if (mode == "unsupported" || mode == "dictionary" || mode == "enum" || mode == "nan" || mode == "infinity" || mode == "cycle") return 0;
            return 4;
        }
        return 0;
    }
}
