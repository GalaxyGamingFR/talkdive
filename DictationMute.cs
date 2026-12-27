// Holds F24 down while T3 Code is recording the microphone (dictation), releases it after.
// Discord binds F24 to "Push to Mute", so you are muted exactly while dictating.
//   DictationMute.exe                 run the watcher (hidden)
//   DictationMute.exe --tap           wait 5 s, then tap F24 (for recording the Discord keybind)
//   DictationMute.exe --match <name>  watch processes starting with <name> instead of "T3 Code"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }

[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { void EnumAudioEndpoints(int flow, int mask, out IMMDeviceCollection c); }

[ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceCollection { void GetCount(out int n); void Item(int i, out IMMDevice d); }

[ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { void Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o); }

[ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionManager2 { void _1(); void _2(); void GetSessionEnumerator(out IAudioSessionEnumerator e); }

[ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionEnumerator { void GetCount(out int n); void GetSession(int i, [MarshalAs(UnmanagedType.IUnknown)] out object s); }

[ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionControl2 {
    void GetState(out int state);
    void _2(); void _3(); void _4(); void _5(); void _6(); void _7(); void _8(); void _9(); void _10(); void _11();
    [PreserveSig] int GetProcessId(out uint pid);
}

static class Program {
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    const byte VK_F24 = 0x87, SCAN_F24 = 0x76;
    static bool held;
    static readonly string LogPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "DictationMute.log");

    static void Key(bool down) { keybd_event(VK_F24, SCAN_F24, down ? 0u : 2u, UIntPtr.Zero); }

    static void Log(string s) {
        try {
            var f = new FileInfo(LogPath);
            if (f.Exists && f.Length > 200000) f.Delete();
            File.AppendAllText(LogPath, DateTime.Now.ToString("s") + "  " + s + Environment.NewLine);
        } catch { }
    }

    static void Set(bool down) {
        if (down == held) return;
        Key(down); held = down;
        Log(down ? "recording: F24 down" : "stopped: F24 up");
    }

    static void Free(object o) { if (o != null) Marshal.ReleaseComObject(o); }

    // Opening devices is the expensive part, so keep their session managers and refresh every ~6 s.
    static readonly List<object> managers = new List<object>();
    static int age;

    static void RefreshDevices(IMMDeviceEnumerator en) {
        foreach (var m in managers) Free(m);
        managers.Clear();
        IMMDeviceCollection devs = null;
        try {
            en.EnumAudioEndpoints(1 /*capture*/, 1 /*active*/, out devs);
            int n; devs.GetCount(out n);
            for (int i = 0; i < n; i++) {
                IMMDevice dev = null;
                try {
                    devs.Item(i, out dev);
                    var iid = typeof(IAudioSessionManager2).GUID;
                    object mgr; dev.Activate(ref iid, 23, IntPtr.Zero, out mgr);
                    managers.Add(mgr);
                } catch (Exception) { /* device just went away */ }
                finally { Free(dev); }
            }
        } finally { Free(devs); }
    }

    static bool Recording(IMMDeviceEnumerator en, string match) {
        if (age++ % 40 == 0) RefreshDevices(en);
        foreach (var mgr in managers) {
            IAudioSessionEnumerator ses = null;
            try {
                ((IAudioSessionManager2)mgr).GetSessionEnumerator(out ses);
                int m; ses.GetCount(out m);
                for (int j = 0; j < m; j++) {
                    object s = null;
                    try {
                        ses.GetSession(j, out s);
                        var c = (IAudioSessionControl2)s;
                        int state; c.GetState(out state);
                        if (state != 1) continue;
                        uint pid; c.GetProcessId(out pid);
                        if (pid == 0) continue;
                        using (var p = Process.GetProcessById((int)pid))
                            if (p.ProcessName.StartsWith(match, StringComparison.OrdinalIgnoreCase)) return true;
                    } catch (Exception) { /* session or process just went away */ }
                    finally { Free(s); }
                }
            } catch (Exception) { age = 0; /* device went away: refresh next time */ }
            finally { Free(ses); }
        }
        return false;
    }
    [MTAThread]
    static void Main(string[] a) {
        if (a.Length > 0 && a[0] == "--tap") { Thread.Sleep(5000); Key(true); Thread.Sleep(150); Key(false); return; }
        string match = a.Length > 1 && a[0] == "--match" ? a[1] : "T3 Code";
        bool first;
        using (var mutex = new Mutex(true, "DictationMute", out first)) {
            if (!first) return;
            Key(false); // clear a key left down by a killed run
            AppDomain.CurrentDomain.ProcessExit += delegate { Set(false); };
            Log("watching " + match);
            IMMDeviceEnumerator en = null;
            while (true) {
                try {
                    if (en == null) en = (IMMDeviceEnumerator)new MMDeviceEnumerator();
                    Set(Recording(en, match));
                } catch (Exception e) { Set(false); Log("error: " + e.Message); en = null; age = 0; Thread.Sleep(5000); }
                Thread.Sleep(150);
            }
        }
    }
}
