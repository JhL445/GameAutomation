// One foreground gesture per process. No listener, file IO or command interpreter.
// Built for x64 on the local machine using the .NET Framework compiler.
using System;
using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Security.Principal;

static class InputOnce {
    [StructLayout(LayoutKind.Sequential)] struct Point { public int x,y; }
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int l,t,r,b; }
    [StructLayout(LayoutKind.Sequential)] struct Mouse {
        public int dx, dy;
        public uint data, flags, time;
        public UIntPtr extra;
    }
    [StructLayout(LayoutKind.Sequential)] struct Key {
        public ushort vk, scan;
        public uint flags, time;
        public UIntPtr extra;
    }
    [StructLayout(LayoutKind.Explicit)] struct Payload {
        [FieldOffset(0)] public Mouse mouse;
        [FieldOffset(0)] public Key key;
    }
    [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public Payload value; }

    [DllImport("user32")] static extern uint SendInput(uint count, Input[] input, int size);
    [DllImport("user32")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32")] static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32")] static extern bool BringWindowToTop(IntPtr window);
    [DllImport("user32")] static extern bool IsIconic(IntPtr window);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint id);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder text, int size);
    [DllImport("user32")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr value);
    [DllImport("user32")] static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32")] static extern bool GetClientRect(IntPtr window, out Rect rect);
    [DllImport("user32")] static extern bool ClientToScreen(IntPtr window, ref Point point);
    [DllImport("user32")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32")] static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32")] static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32")] static extern bool GetCursorPos(out Point point);
    [DllImport("user32")] static extern bool SetCursorPos(int x, int y);
    [DllImport("kernel32")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32")] static extern bool GetProcessTimes(IntPtr proc, out long start, out long exit, out long kernel, out long user);
    [DllImport("kernel32", CharSet=CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr proc, int flags, StringBuilder text, ref int len);

    static IntPtr hwnd;
    static uint pid, thread, dpi;
    static long deadlineMs;
    static int left, top, width, height;
    static string windowClass;
    static ushort scan;
    static MemoryMappedViewAccessor signal;
    static long NowNs() {
        return (long)(Stopwatch.GetTimestamp() * (1000000000.0 / Stopwatch.Frequency));
    }

    // One preselected combat action. No key, coordinate or target can be supplied later.
    static int Arm(string name) {
        Guid id;
        if (!Guid.TryParseExact(name, "N", out id)) return 10;
        using (var mapping = MemoryMappedFile.OpenExisting("Local\\GA-" + name)) {
            signal = mapping.CreateViewAccessor(0, 32);
        }
        long timeout = NowNs() + 8000000000L;
        if (signal.ReadInt32(0) != 0) return 14;
        signal.Write(0, 1);
        while (NowNs() < timeout) {
            int state = signal.ReadInt32(0);
            if (state == 2) {
                Thread.MemoryBarrier();
                long stamp = signal.ReadInt64(8);
                long age = NowNs() - stamp;
                if (stamp <= 0 || age < 0 || age >= 150000000) return 14;
                deadlineMs = (stamp + 150000000) / 1000000;
                return 0;
            }
            if (state != 1) return 14;
            Thread.Sleep(1);
        }
        return 14;
    }

    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    struct MonitorInfo {
        public int cbSize;
        public Rect bounds, work;
        public uint flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string name;
    }
    delegate bool MonitorCallback(IntPtr handle, IntPtr dc, IntPtr rect, IntPtr data);
    [DllImport("user32")] static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr rect, MonitorCallback callback, IntPtr data);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool GetMonitorInfo(IntPtr handle, ref MonitorInfo info);
    [DllImport("user32")] static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("kernel32")] static extern bool TerminateProcess(IntPtr handle, uint exitCode);
    [DllImport("kernel32")] static extern uint WaitForSingleObject(IntPtr handle, uint timeout);
    static Rect secondary;
    static int secondaries;
    static string layout;
    static bool SameLayout() {
        secondaries = 0;
        var items = new System.Collections.Generic.List<string>();
        MonitorCallback collect = delegate(IntPtr handle, IntPtr dc, IntPtr rect, IntPtr data) {
            var m = new MonitorInfo();
            m.cbSize = Marshal.SizeOf(typeof(MonitorInfo));
            if (!GetMonitorInfo(handle, ref m)) return false;
            Rect r = m.bounds;
            if ((m.flags & 1) == 0) { secondary = r; secondaries++; }
            items.Add(Path.GetFileName(m.name) + "," + (m.flags & 1) + "," + r.l + "," + r.t + "," + r.r + "," + r.b);
            return true;
        };
        if (!EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, collect, IntPtr.Zero)) return false;
        items.Sort(StringComparer.Ordinal);
        return items.Count > 0 && String.Join(";", items.ToArray()) == layout;
    }

    static int Check(int held = 0, int direction = 0) {
        if (!SameLayout()) return 22;
        if (Stopwatch.GetTimestamp() * 1000.0 / Stopwatch.Frequency >= deadlineMs) return 14;
        uint owner;
        var cls = new StringBuilder(256);
        if (GetWindowThreadProcessId(hwnd, out owner) != thread || owner != pid ||
            GetClassName(hwnd, cls, cls.Capacity) == 0 || cls.ToString() != windowClass) return 11;
        var origin = new Point();
        Rect rect;
        if (IsIconic(hwnd) || !IsWindowVisible(hwnd) || !GetClientRect(hwnd, out rect) ||
            !ClientToScreen(hwnd, ref origin) || GetDpiForWindow(hwnd) != dpi ||
            origin.x != left || origin.y != top || rect.r != width || rect.b != height) return 12;
        foreach (int key in new int[]{1,2,4,16,17,18,27,91,92,0x73,0x71,0x46,0x4D,0x51,0x45,0x20,0x31,0x32,0x33,0x34,0x52,0x57,0x70,0x4F})
            if (key != held && key != direction && GetAsyncKeyState(key) < 0) return 15;
        return GetForegroundWindow() == hwnd ? 0 : 13;
    }

    static bool Emit(bool mouse, bool release, bool right = false, bool middle = false) {
        var input = new Input();
        if (mouse) input.value.mouse.flags = middle ? (release ? 64u : 32u) :
                                             right ? (release ? 16u : 8u) : (release ? 4u : 2u);
        else {
            input.type = 1;
            input.value.key.scan = scan;
            input.value.key.flags = 8u | (release ? 2u : 0u);
        }
        bool sent = SendInput(1, new[]{input}, Marshal.SizeOf(typeof(Input))) == 1;
        if (sent && !release && signal != null) {
            // The press succeeded. Telemetry must never prevent release.
            try { if (signal.ReadInt64(16)==0) signal.Write(16, NowNs()); } catch { }
            deadlineMs = NowNs() / 1000000 + 2000;
        }
        return sent;
    }

    static int Gesture(bool mouse, int x, int y, int wheel, bool shortWalk=false) {
        int status = Check();
        if (status != 0) return status;
        var old = new Point();
        Point now;
        if (mouse && (GetAncestor(WindowFromPoint(new Point{x=x,y=y}),2) != hwnd ||
                      !GetCursorPos(out old) || !SetCursorPos(x,y))) return 16;
        try {
            if (mouse) {
                // Let a frame-driven UI sample the pointer before button-down.
                Thread.Sleep(240);
                if (!GetCursorPos(out now) || now.x != x || now.y != y ||
                    GetAncestor(WindowFromPoint(now),2) != hwnd) return 16;
            }
            status = Check();
            if (status != 0) return status;
            if (wheel != 0) {
                var input = new Input();
                input.value.mouse.flags = 0x0800;
                input.value.mouse.data = unchecked((uint)wheel);
                if (SendInput(1, new[]{input}, Marshal.SizeOf(typeof(Input))) != 1) return 17;
                Thread.Sleep(180);
                return GetForegroundWindow() == hwnd ? 0 : 19;
            }
            if (!Emit(mouse, false)) return 17;
            bool up;
            try {
                if (!mouse && (scan == 0x11 || scan == 0x1F)) {
#if SP_DAILY
                    const int stepTicks=5; // Allow the avatar to coast without passing through the pickup zone.
#else
                    const int stepTicks=10;
#endif
                    // Back up only a fraction of a normal S hold at the Silver Palace beacon.
                    int ticks = scan == 0x11 ? (shortWalk ? stepTicks : 32) : (shortWalk ? 6 : 16);
                    for (int i=0; i<ticks; ++i) {
                        Thread.Sleep(25);
                        if (Check(scan == 0x11 ? 0x57 : 0x53)!=0) return 19;
                    }
                } else Thread.Sleep(mouse ? 125 : 90);
            }
            finally { up = Emit(mouse, true); }
            if (!up) return 18;
            if (mouse) Thread.Sleep(180); // Keep the release point stable for polling games.
            return GetForegroundWindow() == hwnd ? 0 : 19;
        } finally {
            if (mouse && GetCursorPos(out now) && now.x == x && now.y == y)
                SetCursorPos(old.x, old.y);
        }
    }

    // Longer holds require both a fixed duration and fresh LA heartbeats.
    static int HoldMouse(bool dodge, bool tap, int chargeMs) {
        int status = Check();
        if (status != 0) return status;
        Point cursor;
        if (!GetCursorPos(out cursor) ||
            GetAncestor(WindowFromPoint(cursor), 2) != hwnd) return 16;
        var timer = Stopwatch.StartNew();
        if (!Emit(true, false, dodge)) return 17;
        bool up;
        try {
            if (chargeMs > 0) deadlineMs = NowNs() / 1000000 + chargeMs + 500;
            while (timer.ElapsedMilliseconds < (chargeMs > 0 ? chargeMs : tap ? 90 : 1400)) {
                Thread.Sleep(25);
                status = Check(dodge ? 2 : 1);
                if (status != 0) break;
                if (chargeMs > 0) {
                    long pulse = signal.ReadInt64(24), age = NowNs() - pulse;
                    if (pulse <= 0 || age < 0 || age > 250000000) break;
                }
            }
        } finally { up = Emit(true, true, dodge); }
        if (!up) return 18;
        return status == 0 ? 0 : 19;
    }

    static bool AlivePulse() {
        long pulse = signal.ReadInt64(24), age = NowNs() - pulse;
        return pulse>0 && age>=0 && age<=150000000;
    }

    // A single middle-click. WuWa uses a pulsed helper, NTE a discrete gesture.
    static int TargetLock(bool pulsed) {
        int status = Check();
        if (status != 0) return status;
        if (pulsed && !AlivePulse()) return 14;
        Point point;
        if (!GetCursorPos(out point) || GetAncestor(WindowFromPoint(point), 2) != hwnd) return 16;
        // Commit like other buttons. After DOWN the pre-input frame deadline
        // no longer applies. Never return a retriable stale frame after DOWN.
        if (!Emit(true, false, false, true)) return 17;
        bool released;
        try {
            Thread.Sleep(72);
        } finally { released = Emit(true, true, false, true); }
        if (!released) return 18;
        return Check() == 0 ? 0 : 19;
    }

    // Fixed upper bound per game. The heartbeat can only stop the sequence.
    static int Flurry(int direction, int beats, int periodMs, int pressMs) {
        int status = Check();
        if (status!=0) return status;
        if (!AlivePulse()) return 14;
        if (GetAsyncKeyState(65)<0 || GetAsyncKeyState(68)<0 || GetAsyncKeyState(83)<0) return 15;
        Point point;
        if (!GetCursorPos(out point) || GetAncestor(WindowFromPoint(point),2)!=hwnd) return 16;
        bool held=false, released=true;
        try {
            if (direction!=0) {
                scan = (ushort)(direction==65 ? 0x1e : direction==68 ? 0x20 : direction==83 ? 0x1f : 0x11);
                if (!Emit(false,false)) return 17;
                held=true;
            }
            var timer = Stopwatch.StartNew();
            for (int n=0;n<beats;n++) {
                while (timer.ElapsedMilliseconds < n*periodMs && AlivePulse()) {
                    Thread.Sleep(10);
                    if (Check(0,direction)!=0) return 19;
                }
                if (!AlivePulse() || timer.ElapsedMilliseconds>n*periodMs+65) break;
                if (Check(0,direction)!=0) return 19;
                if (!GetCursorPos(out point) || GetAncestor(WindowFromPoint(point),2)!=hwnd) return 16;
                if (!Emit(true,false)) return 17;
                bool up;
                try {
                    Thread.Sleep(pressMs);
                } finally { up=Emit(true,true); }
                if (!up) return 18;
                signal.Write(4,n+1);
            }
        } finally {
            if (held) released=Emit(false,true);
        }
        if (!released) return 18;
        if (signal.ReadInt32(4)==0) return held ? 19 : 14;
        return Check();
    }

    // A pulse from fresh Silver Palace combat observations is required throughout E.
    static int HeatDrain() {
        int status = Check();
        if (status != 0) return status;
        if (!AlivePulse()) return 14;
        scan=0x12;
        if (!Emit(false,false)) return 17;
        bool up;
        try {
            deadlineMs=NowNs()/1000000+6800;
            var timer=Stopwatch.StartNew();
            while(timer.ElapsedMilliseconds<6550) {
                long pulse=signal.ReadInt64(24), age=NowNs()-pulse;
                if(pulse<=0 || age<0 || age>250000000) break;
                Thread.Sleep(18);
                status=Check(0x45);
                if(status!=0) break;
            }
        } finally { up=Emit(false,true); }
        if(!up) return 18;
        return status==0 ? 0 : 19;
    }

    static int Run(string[] a) {
        if (a.Length != 16 && a.Length != 17) return 10;
        bool gen = a[5].EndsWith(@"\Genshin Impact Game\YuanShen.exe", StringComparison.OrdinalIgnoreCase)
            && a[6]=="UnityWndClass";
        bool wu = a[5].EndsWith(@"\Wuthering Waves Game\Client\Binaries\Win64\Client-Win64-Shipping.exe",StringComparison.OrdinalIgnoreCase)
            && a[6]=="UnrealWindow";
        bool nte = a[5].EndsWith(@"\Neverness To Everness\Client\WindowsNoEditor\HT\Binaries\Win64\HTGame.exe",StringComparison.OrdinalIgnoreCase)
            && a[6]=="UnrealWindow";
        bool sp = a[5].EndsWith(@"\Silver Palace\SilverPalace\Binaries\Win64\SilverPalaceClient-Win64-Shipping.exe",StringComparison.OrdinalIgnoreCase)
            && a[6]=="UnrealWindow";
        bool spLauncher=a[5].EndsWith(@"\SilverPalaceLauncherGlobal\1.2.8.2345\SilverPalaceLauncherGlobal.exe",StringComparison.OrdinalIgnoreCase)
            && a[6]=="Qt693QWindowOwnDCIcon";
        bool spSweep=sp && (a[0]=="sp_sweep_left" || a[0]=="sp_sweep_right");
        bool spTurn=spSweep || (sp && (a[0]=="sp_trim_left" || a[0]=="sp_trim_right"));
        bool nteStep=nte && a[0]=="nte_step";
        bool spStep=sp && (a[0]=="sp_step" || a[0]=="sp_backstep");
        bool spPulse=sp && a.Length==17 && (a[0]=="sp_heat" || a[0]=="sp_heavy" || a[0]=="sp_normals");
        if(sp && !spPulse && !(a.Length==16 && (spTurn || spStep || a[0]=="focus" || a[0]=="close_field" ||
            a[0]=="escape" || a[0]=="reviewed_click" || a[0]=="field_guide" || a[0]=="field_walk" ||
            a[0]=="field_interact" || a[0]=="field_burst" || a[0]=="field_left" || a[0]=="field_right"))) return 20;
        bool field = gen || wu || nte || sp;
        bool place = a[0]=="place_field", retire = a[0]=="close_field";
        int chargeMs = (wu && a.Length==17) ? (a[0]=="wu_charge" ? 2050 : a[0]=="wu_sustain" ? 4850 : 0) : 0;
        if (gen && a.Length==17 && a[0]=="gi_charge") chargeMs = 3690;
        bool giChain = gen && a.Length==17 && (a[0]=="gi_pair" || a[0]=="gi_triple" || a[0]=="gi_series");
        bool wuChain = wu && a.Length==17 && (a[0]=="wu_pair" || a[0]=="wu_series" || a[0]=="wu_link");
        bool flurry = wu && a.Length==17 && (a[0]=="wu_flurry" || a[0]=="wu_advance" || a[0]=="wu_return"
                       || a[0]=="wu_strafe_left" || a[0]=="wu_strafe_right");
        bool wuLock = wu && a.Length==17 && a[0]=="wu_lock";
        bool chain = nte && a.Length==17 && (a[0]=="nte_chain" || a[0]=="nte_extend");
        bool nteLock = nte && a.Length==16 && a[0]=="nte_lock";
        bool battle = spPulse || nteLock || giChain || wuChain || chain || wuLock || flurry || chargeMs>0 || (wu && a[0]=="field_echo") || a[0]=="field_heavy" || a[0]=="field_attack" || a[0]=="field_skill" || a[0]=="field_burst"
                || a[0]=="field_1" || a[0]=="field_2" || a[0]=="field_3" || ((gen || nte) && a[0]=="field_4");
        bool fine = (gen || nte) && (a[0]=="field_fine_left" || a[0]=="field_fine_right");
        bool turn = spTurn || fine || (field && (a[0]=="field_left" || a[0]=="field_right"));
        bool genMenu = gen && (a[0]=="genshin_events" || a[0]=="genshin_pass");
        bool local = nteStep || spStep || turn || battle || genMenu || (nte && a[0]=="nte_guide") || a[0]=="field_guide" || a[0]=="field_map" || a[0]=="field_interact" || a[0]=="field_walk" || ((gen || nte) && a[0]=="field_back");
        if (!field && (local || place || retire)) return 20;
        bool railEntry = a[0]=="rail_entry_focus" && a[6]=="UnityWndClass"
            && a[5].EndsWith(@"\Star Rail Game\StarRail.exe", StringComparison.OrdinalIgnoreCase);
        bool entryFocus = railEntry || (nte && a[0]=="nte_entry_focus") || (wu && a[0]=="wu_entry_focus")
            || (gen && (a[0]=="genshin_entry_focus" || a[0]=="genshin_guide_focus"));
        bool bagTabs = wu && a[0] == "wu_bag_tabs_down";
        bool rewardDown = wu && a[0] == "wu_reward_down";
        bool eventsDown = bagTabs || (wu && a[0] == "wu_events_down");
        if (field && !eventsDown && !rewardDown && !entryFocus && !place && !retire && !local && a[0]!="focus" && a[0]!="escape" && a[0]!="reviewed_click") return 20;
        if (a.Length == 17 && !battle && !a[0].StartsWith("zzz_", StringComparison.Ordinal)) return 10;
        int wheel = rewardDown ? -120 : eventsDown || a[0] == "guide_down" ? -360 : a[0] == "guide_up" ? 360 : 0;
        bool reviewed = a[0] == "reviewed_click" || wheel != 0;
        bool focus = entryFocus || a[0] == "focus";
        bool move = place || a[0] == "place_zzz", close = retire || a[0] == "close_zzz";
        bool attack = a[0] == "zzz_hold_attack";
        bool dodge = a[0] == "zzz_hold_dodge";
        bool tap = a[0] == "zzz_tap_attack";
        bool zkey = attack || dodge || tap || a[0] == "zzz_next" || a[0] == "zzz_special" ||
                     a[0] == "zzz_ultimate" || a[0] == "zzz_benefits" || a[0] == "f1" || a[0] == "f2" || a[0] == "f3" || a[0] == "interact" || a[0] == "map";
        if (!local && !zkey && !move && !close && !reviewed && !focus && a[0] != "escape" && a[0] != "click" && a[0] != "f4") return 10;
        scan = (ushort)(a[0] == "f4" ? 0x3E : a[0] == "f3" ? 0x3D :
                        a[0] == "f2" ? 0x3C : a[0] == "f1" ? 0x3B : a[0] == "zzz_benefits" ? 0x18 :
                        a[0] == "interact" ? 0x21 : a[0] == "map" ? 0x32 : a[0] == "zzz_ultimate" ? 0x10 :
                        a[0] == "zzz_next" ? 0x39 : a[0] == "zzz_special" ? 0x12 : 0x01);
        if (local) {
            switch (a[0]) {
                case "nte_step": if (!nteStep) return 20; scan=0x11; break;
                case "sp_step": if (!spStep) return 20; scan=0x11; break;
                case "sp_backstep": if (!spStep) return 20; scan=0x1F; break;
                case "sp_sweep_left": case "sp_sweep_right": case "sp_trim_left": case "sp_trim_right": if (!spTurn) return 20; break;
                case "sp_heat": case "sp_heavy": case "sp_normals": if (!spPulse) return 20; break;
                case "field_left": case "field_right": case "field_fine_left": case "field_fine_right": break;
                case "nte_guide": if (!nte) return 20; scan = 0x3B; break;
                case "genshin_events": scan = 0x3F; break;
                case "genshin_pass": scan = 0x3E; break;
                case "field_guide": scan = (ushort)(gen ? 0x3B : 0x3C); break;
                case "field_map": scan = 0x32; break;
                case "field_interact": scan = 0x21; break;
                case "field_1": scan = 0x02; break;
                case "field_2": scan = 0x03; break;
                case "field_3": scan = 0x04; break;
                case "field_4": scan = 0x05; break;
                case "field_skill": scan = 0x12; break;
                case "field_burst": scan = (ushort)((gen || nte || sp) ? 0x10 : 0x13); break;
                case "field_walk": scan = 0x11; break;
                case "field_back": scan = 0x1F; break;
                case "field_attack": tap = true; break;
                case "nte_chain": case "nte_extend": if (!chain) return 20; break;
                case "gi_pair": case "gi_triple": case "gi_series": if (!giChain) return 20; break;
                case "wu_pair": case "wu_series": case "wu_link": if (!wuChain) return 20; break;
                case "nte_lock": if (!nteLock) return 20; break;
                case "wu_lock": if (!wuLock) return 20; break;
                case "wu_flurry": case "wu_advance": case "wu_return": case "wu_strafe_left": case "wu_strafe_right":
                    if (!flurry) return 20;
                    break;
                case "field_heavy": attack = true; break;
                case "gi_charge": case "wu_charge": case "wu_sustain": if (chargeMs == 0) return 20; attack=true; break;
                case "field_echo": scan = 0x10; break;
                default: return 10;
            }
        }
        bool mouse = (reviewed && !rewardDown) || a[0] == "click";
        pid = uint.Parse(a[1]); hwnd = new IntPtr(long.Parse(a[2]));
        thread = uint.Parse(a[3]); long startMs = long.Parse(a[4]);
        string path = a[5]; windowClass = a[6];
        left = int.Parse(a[7]); top = int.Parse(a[8]);
        width = int.Parse(a[9]); height = int.Parse(a[10]); dpi = uint.Parse(a[11]);
        deadlineMs = long.Parse(a[12]);
        layout = a[13];
        int x = int.Parse(a[14]), y = int.Parse(a[15]);
        bool uhd = width == 3840 && height == 2160;
        if(sp && a[0]=="reviewed_click") {
            int scale=uhd?2:1;
            int xx=x/scale, yy=y/scale;
            if(!((xx==960 && yy==765) || (xx==665 && yy==236) || (xx==366 && yy==236) ||
                 (xx==384 && yy==614) || ((xx==707 || xx==991 || xx==1275) && yy==560) ||
                 (xx==1465 && yy==987) || (xx==1495 && yy==990)
#if SP_DAILY
                 || (xx==960 && yy==848) ||
                 (xx==1544 && yy==359) ||
                 (xx==1117 && yy==949) ||
                 (xx==1033 && yy==589) ||
                 (xx==1160 && yy==763) ||
                 (xx==1190 && yy==995) ||
                 (xx==715 && yy==995) ||
                 (xx==1463 && yy==473) ||
                 (xx==880 && yy==68) ||
                 (xx==785 && yy==79) ||
                 (xx==1415 && yy==996) ||
                 (xx==404 && yy==573) ||
                 (xx==548 && yy==438) ||
                 (xx==337 && yy==125) ||
                 (xx==397 && yy==464) ||
                 (xx==1415 && yy==326) ||
                 (xx==290 && yy==988) ||
                 (xx==1540 && yy==988) ||
                 (xx==328 && yy==688) ||
                 (xx==328 && yy==602) ||
                 (xx==328 && yy==515) ||
                 (xx==328 && yy==428) ||
                 (xx==328 && yy==342)
#endif
                )) return 20;
        }
        if(spLauncher && (a.Length!=16 || width!=2268 || height!=1288 ||
          (a[0]!="focus" && !(a[0]=="click" && x==1955 && y==1032)))) return 20;
        if (railEntry && !uhd && (width != 1920 || height != 1080)) return 20;
        bool railUhd = width == 3840 && height == 2160 && windowClass == "UnityWndClass"
            && String.Equals(Path.GetFileName(path), "StarRail.exe", StringComparison.OrdinalIgnoreCase);
        int guideScale = (railUhd || (eventsDown && uhd)) ? 2 : 1;
        if (rewardDown && (x != 0 || y != 0)) return 20;
        if (wheel != 0 && !rewardDown && (eventsDown ? (x != (bagTabs ? 76 : 260) * guideScale || y != 678 * guideScale)
                                     : (x != 448 * guideScale || y != 675 * guideScale))) return 20;
        if (width <= 0 || height <= 0 || x < 0 || y < 0 || x >= width || y >= height) return 10;
        if (SetThreadDpiAwarenessContext(new IntPtr(-4)) == IntPtr.Zero) return 12;
        IntPtr process = OpenProcess(close ? 0x101001u : 0x1000u, false, pid);
        if (process == IntPtr.Zero) return 11;
        try {
            int len = 32768;
            var image = new StringBuilder(len);
            long created, exit, kernel, user;
            if (!QueryFullProcessImageName(process,0,image,ref len) ||
                !String.Equals(path, image.ToString(), StringComparison.OrdinalIgnoreCase) ||
                !GetProcessTimes(process,out created,out exit,out kernel,out user) ||
                Math.Abs(created/10000 - 11644473600000L - startMs) > 2) return 11;
            if (move || close) {
                if (!field && (!path.EndsWith(@"\Zenless Zone Zero\games\ZenlessZoneZero Game\ZenlessZoneZero.exe", StringComparison.OrdinalIgnoreCase)
                    || windowClass != "UnityWndClass")) return 20;
                int status = Check();
                if (status != 0 && status != 13) return status;
                if (close)
                    return TerminateProcess(process, 0) && WaitForSingleObject(process, 8000) == 0 ? 0 : 21;
                if (secondaries != 1 || secondary.r-secondary.l != 1920 || secondary.b-secondary.t != 1080) return 20;
                return SetWindowPos(hwnd,IntPtr.Zero,secondary.l,secondary.t,1920,1080,0x4014) ? 0 : 21;
            }
            // The normal click remains entry-only. Reviewed demonstrations require the known layout.
            var principal = new WindowsPrincipal(WindowsIdentity.GetCurrent());
            if (field) {
                if (!uhd && (width!=1920 || height!=1080)) return 20;
            } else if (!spLauncher && (zkey || focus || reviewed || principal.IsInRole(WindowsBuiltInRole.Administrator))) {
                if (path.EndsWith(@"\Neverness To Everness\NTELauncher\NTEGame.exe",StringComparison.OrdinalIgnoreCase)) {
                    if (windowClass!="Qt51517QWindowOwnDC" || !((width==2240 && height==1260) || (width==1280 && height==720))) return 20;
                    if (!focus && (a[0]!="click" || x<width*.855 || x>width*.91 || y<height*.865 || y>height*.90)) return 20;
                } else if (path.EndsWith(@"\Wuthering Waves\3.1.0.1\launcher_main.exe",StringComparison.OrdinalIgnoreCase)
                        || path.EndsWith(@"\Wuthering Waves\3.2.0.2\launcher_main.exe",StringComparison.OrdinalIgnoreCase)
                        || path.EndsWith(@"\Wuthering Waves\3.2.0.3\launcher_main.exe",StringComparison.OrdinalIgnoreCase)) {
                    if (!windowClass.StartsWith("HwndWrapper[launcher_main;;",StringComparison.Ordinal)
                        || width!=2289 || height!=1372) return 20;
                    if (a[0]!="focus" && (a[0]!="click" || x<1900 || x>2040 || y<1200 || y>1235)) return 20;
                } else if (path.EndsWith(@"\Zenless Zone Zero\HYP.exe", StringComparison.OrdinalIgnoreCase)) {
                    if (windowClass != "Qt51517QWindowIcon" ||
                        !((width == 2240 && height == 1260) || (width == 1280 && height == 720))) return 20;
                    if (!focus && (a[0] != "click" || x < width*.805 || x > width*.848 ||
                                   y < height*.858 || y > height*.896)) return 20;
                } else {
                    bool zzz = path.EndsWith(@"\ZenlessZoneZero Game\ZenlessZoneZero.exe", StringComparison.OrdinalIgnoreCase);
                    if (windowClass != "UnityWndClass") return 20;
                    if (zzz) {
                        if (!zkey && !focus && a[0] != "escape" && a[0] != "click" && a[0] != "reviewed_click") return 20;
                    } else if (zkey || !String.Equals(Path.GetFileName(path), "StarRail.exe", StringComparison.OrdinalIgnoreCase)) return 20;
                    if ((zzz || focus || reviewed) && !railUhd && !(zzz && uhd) && (width != 1920 || height != 1080)) return 20;
                    if (mouse && !reviewed && (x < width*0.35 || x > width*0.65 || y < height*0.82)) return 20;
                }
            }
            if (focus) {
                int status = Check();
                if (status != 13) return status;
                if (!SetForegroundWindow(hwnd)) {
                    if (Check() != 13) return 13;
                    bool nteLauncher = windowClass == "Qt51517QWindowOwnDC" &&
                        path.EndsWith(@"\Neverness To Everness\NTELauncher\NTEGame.exe", StringComparison.OrdinalIgnoreCase);
                    bool wuLauncher = a[0]=="focus" && width==2289 && height==1372
                        && windowClass.StartsWith("HwndWrapper[launcher_main;;",StringComparison.Ordinal)
                        && path.EndsWith(@"\launcher_main.exe",StringComparison.OrdinalIgnoreCase);
                    if (!entryFocus && windowClass != "Qt51517QWindowIcon" && !nteLauncher && !wuLauncher && !spLauncher && !sp) return 13;
                    if (!entryFocus && !SetWindowPos(hwnd,new IntPtr(-1),0,0,0,0,3)) return 13;
                    try {
                        if (!entryFocus || a[0]=="genshin_guide_focus") BringWindowToTop(hwnd);
                        Thread.Sleep(200);
                        // Fixed empty strip on a reviewed launcher, login or retained guide.
                        // Never move a game window or activate a covered point.
                        Point old, pos;
                        var title = new Point{x=left+width/2,y=top+height/80};
                        if (Check()==13 && GetAncestor(WindowFromPoint(title),2)==hwnd &&
                            GetCursorPos(out old) && SetCursorPos(title.x,title.y)) {
                            try {
                                Thread.Sleep(100);
                                if (Check()==13 && GetCursorPos(out pos) && pos.x==title.x && pos.y==title.y &&
                                    GetAncestor(WindowFromPoint(pos),2)==hwnd && Emit(true,false)) {
                                    bool up;
                                    try { Thread.Sleep(80); } finally { up=Emit(true,true); }
                                    if (!up) return 18;
                                }
                            } finally {
                                if (GetCursorPos(out pos) && pos.x==title.x && pos.y==title.y) SetCursorPos(old.x,old.y);
                            }
                        }
                    } finally { if (!entryFocus) SetWindowPos(hwnd,new IntPtr(-2),0,0,0,0,3); }
                }
                Thread.Sleep(100);
                return Check();
            }
            if (a.Length == 17) {
                if (!battle && (!zkey || !path.EndsWith(@"\ZenlessZoneZero Game\ZenlessZoneZero.exe", StringComparison.OrdinalIgnoreCase)))
                    return 20;
                int ready = Arm(a[16]);
                if (ready != 0) return ready;
            }
            if (turn) {
                for (int n=0;n<(spSweep ? 26 : spTurn ? 2 : fine ? 4 : 8);n++) {
                    int result=Check();
                    if (result!=0) return result;
                    var input=new Input();
                    input.value.mouse.flags=1;
                    input.value.mouse.dx=(a[0]=="sp_sweep_left" || a[0]=="sp_trim_left" || a[0]=="field_left" || a[0]=="field_fine_left") ? -45 : 45;
                    if (SendInput(1,new[]{input},Marshal.SizeOf(typeof(Input)))!=1) return 17;
                    Thread.Sleep(12);
                }
                return Check();
            }
            if (spPulse) {
                if(a[0]=="sp_heat") return HeatDrain();
                if(a[0]=="sp_heavy") return HoldMouse(false,false,1800);
                return Flurry(0,4,162,85);
            }
            if (wuLock || nteLock) return TargetLock(wuLock);
            // Gallery GT: first to last press 1802 ms, median hold 85 ms.
            if (chain) return Flurry(0, a[0]=="nte_chain" ? 13 : 4, 150, 85);
            // L1 demonstrations: only stationary attacks, never auto-interact.
            if (giChain) return Flurry(0, a[0]=="gi_series" ? 8 : a[0]=="gi_triple" ? 3 : 2,
                                       a[0]=="gi_series" ? 175 : 140, 70);
            if (wuChain) return Flurry(0, a[0]=="wu_series" ? 12 : a[0]=="wu_link" ? 11 : 2,
                                       a[0]=="wu_series" ? 175 : 160, 75);
            if (flurry) return Flurry(a[0]=="wu_advance" ? 87 : a[0]=="wu_return" ? 83 : a[0]=="wu_strafe_left" ? 65 :
                                      a[0]=="wu_strafe_right" ? 68 : 0, 4, 160, 70);
            if (attack || dodge || tap) return HoldMouse(dodge,tap,chargeMs);
            return Gesture(mouse, left+x, top+y, wheel,spStep || nteStep);
        } finally { CloseHandle(process); }
    }

    static int Main(string[] args) {
        try { return Run(args); } catch { return 21; }
        finally { if (signal != null) signal.Dispose(); }
    }
}
