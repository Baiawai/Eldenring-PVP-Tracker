using System;
using System.IO;

/// <summary>Reads parent commands and detects a closed elevated-helper pipe.</summary>
internal static class SteamPeerCommandLoop {
    internal static void Run(TextReader input, Action<string> dispatch, Action disconnect, bool elevated) {
        try {
            string line;
            while ((line = input.ReadLine()) != null) {
                if (elevated && line == "__shutdown__") return;
                dispatch(line);
            }
        } catch (IOException) {
            // A broken command pipe means the parent is gone or has stopped.
        } finally {
            if (elevated) disconnect();
        }
    }
}
