using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Threading;

// The data side of the tray app: the snapshot `acm status --json` prints, the call that fetches it, and the few settings the app keeps.
// Written for the C# 5 compiler that ships with .NET Framework 4, so install.ps1 can build it on any Windows 10 or 11.
namespace Acm
{
    // Reads values out of the dictionaries and arrays JavaScriptSerializer returns. Older acm versions leave some keys out,
    // so every reader takes a missing key
    static class J
    {
        public static Dictionary<string, object> Dict(object o)
        {
            return o as Dictionary<string, object>;
        }

        public static object Get(Dictionary<string, object> d, string key)
        {
            object v;
            return d != null && d.TryGetValue(key, out v) ? v : null;
        }

        public static string Str(Dictionary<string, object> d, string key)
        {
            return Get(d, key) as string;
        }

        public static double? Num(Dictionary<string, object> d, string key)
        {
            object v = Get(d, key);
            if (v == null || v is string || v is bool) return null;
            try { return Convert.ToDouble(v, CultureInfo.InvariantCulture); }
            catch (Exception) { return null; }
        }

        public static bool Bool(Dictionary<string, object> d, string key)
        {
            object v = Get(d, key);
            return v is bool && (bool)v;
        }

        public static IEnumerable<object> List(Dictionary<string, object> d, string key)
        {
            System.Collections.IEnumerable v = Get(d, key) as System.Collections.IEnumerable;
            if (v == null || v is string) return new object[0];
            return v.Cast<object>();
        }
    }

    // One usage window. Name is Week for Claude, and Week or 30d for Codex, depending on the plan
    sealed class UsageWindow
    {
        public string Name;
        public double Pct;
        public double? ResetsAt;

        public static UsageWindow From(object o)
        {
            Dictionary<string, object> d = J.Dict(o);
            if (d == null) return null;
            UsageWindow w = new UsageWindow();
            w.Name = J.Str(d, "name");
            w.Pct = J.Num(d, "pct") ?? 0;
            w.ResetsAt = J.Num(d, "resets_at");
            return w;
        }
    }

    // A per-model weekly limit, such as Fable or Sonnet only. Applies tells whether the limit is for the model this pick counts
    sealed class Scoped
    {
        public string Name;
        public string Short;
        public bool Applies;
        public UsageWindow Window;
    }

    sealed class Account
    {
        public string Id;
        public string Tool;
        public string Label;
        public string Email;
        public string Plan;
        // null for an account with no 5-hour limit, which is a verified Ultra account
        public UsageWindow FiveHour;
        public UsageWindow SevenDay;
        // The other windows of an account with several long windows, like Codex. Picks count them too
        public List<UsageWindow> Extra = new List<UsageWindow>();
        public List<Scoped> Scoped = new List<Scoped>();
        public bool Exhausted;
        public double? UpdatedAt;
        public string Source;
        public string PollNote;
        public int Sessions;
        // Reserved is true for the primary account. ReserveHeld is also true when it passed the reserve threshold and was left out of picks
        public bool Reserved;
        public bool ReserveHeld;
        // An account that Codex reported as unavailable for now
        public bool Denied;

        public bool LoggedIn { get { return Email != null; } }

        public static Account From(object o)
        {
            Dictionary<string, object> d = J.Dict(o);
            Account a = new Account();
            a.Id = J.Str(d, "id") ?? "?";
            a.Tool = J.Str(d, "tool") ?? "claude";
            a.Label = J.Str(d, "label") ?? a.Id;
            a.Email = J.Str(d, "email");
            a.Plan = J.Str(d, "plan");
            a.FiveHour = UsageWindow.From(J.Get(d, "five_hour"));
            a.SevenDay = UsageWindow.From(J.Get(d, "seven_day")) ?? new UsageWindow();
            foreach (object e in J.List(d, "extra"))
            {
                UsageWindow w = UsageWindow.From(e);
                if (w != null) a.Extra.Add(w);
            }
            foreach (object e in J.List(d, "scoped"))
            {
                Dictionary<string, object> sd = J.Dict(e);
                if (sd == null) continue;
                Scoped s = new Scoped();
                s.Name = J.Str(sd, "name") ?? "?";
                s.Short = J.Str(sd, "short") ?? s.Name;
                s.Applies = J.Bool(sd, "applies");
                s.Window = UsageWindow.From(e);
                a.Scoped.Add(s);
            }
            a.Exhausted = J.Bool(d, "exhausted");
            a.UpdatedAt = J.Num(d, "updated_at");
            a.Source = J.Str(d, "source");
            a.PollNote = J.Str(d, "poll_note");
            a.Sessions = Fmt.Whole(J.Num(d, "sessions") ?? 0, 1e9);
            a.Reserved = J.Bool(d, "reserved");
            a.ReserveHeld = J.Bool(d, "reserve_held");
            a.Denied = J.Bool(d, "denied");
            return a;
        }
    }

    sealed class Session
    {
        public int Pid;
        public string Tool;
        public string Label;
        public string Cwd;
        public double ElapsedS;
        // acm if the session was started through acm, otherwise claude or codex
        public string Via;
    }

    sealed class Next
    {
        public string Id;
        public string Label;
        public string Why;

        public static Next From(object o)
        {
            Dictionary<string, object> d = J.Dict(o);
            if (d == null) return null;
            Next n = new Next();
            n.Id = J.Str(d, "id") ?? "";
            n.Label = J.Str(d, "label") ?? n.Id;
            n.Why = J.Str(d, "why") ?? "";
            return n;
        }
    }

    // Antigravity usage. agy holds one account, so acm only shows it. Each group of models shares a weekly limit
    sealed class Antigravity
    {
        public List<UsageWindow> Groups = new List<UsageWindow>();
        public double? UpdatedAt;
        public string PollNote;
    }

    // Same shape as the `acm status --json` output
    sealed class Snapshot
    {
        public double GeneratedAt;
        public string Mode = "usage";
        public List<Account> Accounts = new List<Account>();
        public List<Session> Sessions = new List<Session>();
        // Tools that have accounts
        public List<string> Tools = new List<string>();
        public Dictionary<string, Next> NextByTool = new Dictionary<string, Next>();
        // null when agy is not installed or its usage was never read
        public Antigravity Antigravity;

        public static Snapshot Parse(string json)
        {
            JavaScriptSerializer reader = new JavaScriptSerializer();
            reader.MaxJsonLength = int.MaxValue;
            Dictionary<string, object> d = J.Dict(reader.DeserializeObject(json));
            if (d == null) throw new FormatException("the output is not a JSON object");
            Snapshot s = new Snapshot();
            s.GeneratedAt = J.Num(d, "generated_at") ?? 0;
            s.Mode = J.Str(d, "mode") ?? "usage";
            foreach (object a in J.List(d, "accounts"))
            {
                if (J.Dict(a) != null) s.Accounts.Add(Account.From(a));
            }
            foreach (object e in J.List(d, "sessions"))
            {
                Dictionary<string, object> sd = J.Dict(e);
                if (sd == null) continue;
                Session x = new Session();
                x.Pid = Fmt.Whole(J.Num(sd, "pid") ?? 0, 1e9);
                x.Tool = J.Str(sd, "tool") ?? "claude";
                x.Label = J.Str(sd, "label");
                x.Cwd = J.Str(sd, "cwd");
                x.ElapsedS = J.Num(sd, "elapsed_s") ?? 0;
                x.Via = J.Str(sd, "via") ?? "acm";
                s.Sessions.Add(x);
            }
            foreach (object t in J.List(d, "tools"))
            {
                if (t is string) s.Tools.Add((string)t);
            }
            if (s.Tools.Count == 0) s.Tools.Add("claude");
            Dictionary<string, object> byTool = J.Dict(J.Get(d, "next_by_tool"));
            if (byTool != null)
            {
                foreach (KeyValuePair<string, object> kv in byTool)
                {
                    Next n = Next.From(kv.Value);
                    if (n != null) s.NextByTool[kv.Key] = n;
                }
            }
            // Older acm versions send only the next pick for Claude
            Next claude = Next.From(J.Get(d, "next"));
            if (claude != null && !s.NextByTool.ContainsKey("claude")) s.NextByTool["claude"] = claude;
            Dictionary<string, object> agy = J.Dict(J.Get(d, "antigravity"));
            if (agy != null)
            {
                s.Antigravity = new Antigravity();
                foreach (object g in J.List(agy, "groups"))
                {
                    UsageWindow w = UsageWindow.From(g);
                    if (w != null) s.Antigravity.Groups.Add(w);
                }
                s.Antigravity.UpdatedAt = J.Num(agy, "updated_at");
                s.Antigravity.PollNote = J.Str(agy, "poll_note");
            }
            return s;
        }

        public List<Account> AccountsOf(string tool)
        {
            return Accounts.Where(a => a.Tool == tool).ToList();
        }

        public Next NextFor(string tool)
        {
            Next n;
            return NextByTool.TryGetValue(tool, out n) ? n : null;
        }

        // Tools the widget shows, in tray window order. If all chosen tools are gone, show the first tool
        public List<string> WidgetList(ICollection<string> chosen)
        {
            List<string> list = Tools.Where(chosen.Contains).ToList();
            if (list.Count == 0) list.Add(Tools[0]);
            return list;
        }

        // Show 5h if any signed-in account of the tool has a 5-hour limit. If none has one, drop the 5h column
        public bool ShowsFiveHour(string tool)
        {
            return AccountsOf(tool).Any(a => a.LoggedIn && a.FiveHour != null);
        }

        // Per-model weekly limits to show as widget columns: each limit any signed-in account has, in order of first appearance
        public List<Scoped> ScopeColumns(string tool)
        {
            List<Scoped> columns = new List<Scoped>();
            foreach (Account a in AccountsOf(tool).Where(a => a.LoggedIn))
            {
                foreach (Scoped s in a.Scoped)
                {
                    if (!columns.Any(c => c.Name == s.Name)) columns.Add(s);
                }
            }
            return columns;
        }

        // Name of the long window column. If window lengths differ across accounts (Codex free and paid), use Limit
        public string LongWindowName(string tool)
        {
            List<string> names = AccountsOf(tool).Where(a => a.LoggedIn && a.SevenDay.Name != null)
                .Select(a => a.SevenDay.Name).Distinct().ToList();
            return names.Count == 1 ? names[0] : names.Count == 0 ? Fmt.Week : "Limit";
        }
    }

    static class ToolInfo
    {
        public static string Name(string tool)
        {
            switch (tool)
            {
                case "claude": return "Claude";
                case "codex": return "Codex";
                case "antigravity": return "Antigravity";
                default: return tool.Length == 0 ? tool : char.ToUpperInvariant(tool[0]) + tool.Substring(1);
            }
        }

        public static string LoginHint(Account account)
        {
            return account.Tool == "codex" ? "acm -a " + account.Id + " login --device-auth" : "acm -a " + account.Id + " auth login";
        }
    }

    static class Fmt
    {
        public const string FiveHour = "5h";
        public const string Week = "Week";

        // Set when a saved snapshot is drawn into a picture, so the times in it do not move with the clock
        public static double? FixedNow;

        public static double Now
        {
            get { return FixedNow ?? (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }
        }

        // Clamp the range so a huge value from a corrupt usage file cannot overflow the conversion
        public static int Whole(double x, double limit)
        {
            if (double.IsNaN(x) || double.IsInfinity(x)) return 0;
            return (int)Math.Min(Math.Max(Math.Round(x), -limit), limit);
        }

        public static string Duration(double seconds)
        {
            int s = Math.Max(0, Whole(seconds, 1e9));
            int d = s / 86400, h = (s % 86400) / 3600, m = (s % 3600) / 60;
            if (d > 0) return d + "d " + h + "h";
            if (h > 0) return h + "h " + m + "m";
            return m + "m";
        }

        // Shorter than Duration, for the widget: "1d7h" instead of "1d 7h"
        public static string ShortDuration(double? ts)
        {
            if (ts == null) return "";
            int s = Math.Max(0, Whole(ts.Value - Now, 1e9));
            int d = s / 86400, h = (s % 86400) / 3600, m = (s % 3600) / 60;
            if (d > 0) return d + "d" + h + "h";
            if (h > 0) return h + "h" + m + "m";
            return m + "m";
        }

        public static string ResetIn(double? ts)
        {
            if (ts == null) return "";
            double left = ts.Value - Now;
            return left <= 0 ? "Already reset" : "Resets in " + Duration(left);
        }

        // Claude sends names like "Ultra" and Codex sends lowercase ones like "plus", so capitalize only the first letter
        public static string Plan(string plan)
        {
            return plan.Length == 0 ? plan : char.ToUpperInvariant(plan[0]) + plan.Substring(1);
        }

        public static string Percent(double pct)
        {
            return Whole(pct, 999) + "%";
        }

        public static string Folder(string path)
        {
            if (path == null) return "?";
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string shown = home.Length > 0 && path.StartsWith(home, StringComparison.OrdinalIgnoreCase) ? "~" + path.Substring(home.Length) : path;
            string[] parts = shown.Split(new[] { '\\', '/' }, StringSplitOptions.RemoveEmptyEntries);
            return parts.Length > 2 ? "…\\" + parts[parts.Length - 2] + "\\" + parts[parts.Length - 1] : shown;
        }

        public static string Clock(double ts)
        {
            return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(ts).ToLocalTime().ToString("t", CultureInfo.CurrentCulture);
        }
    }

    // What the app remembers between runs. It lives in acm's state folder, next to the files acm keeps
    sealed class Settings
    {
        public bool WidgetVisible = true;
        public List<string> WidgetTools = new List<string> { "claude" };
        // Where the widget was last dragged. null until it is moved
        public double? WidgetLeft;
        public double? WidgetTop;

        public static string StateDir
        {
            get
            {
                string home = Environment.GetEnvironmentVariable("ACM_HOME");
                return string.IsNullOrEmpty(home)
                    ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".acm") : home;
            }
        }

        static string FilePath { get { return Path.Combine(StateDir, "tray-app.json"); } }

        public static Settings Load()
        {
            Settings s = new Settings();
            try
            {
                Dictionary<string, object> d = J.Dict(new JavaScriptSerializer().DeserializeObject(File.ReadAllText(FilePath, Encoding.UTF8)));
                if (d == null) return s;
                if (J.Get(d, "widget_visible") is bool) s.WidgetVisible = J.Bool(d, "widget_visible");
                List<string> tools = J.List(d, "widget_tools").OfType<string>().ToList();
                if (tools.Count > 0) s.WidgetTools = tools;
                s.WidgetLeft = J.Num(d, "widget_left");
                s.WidgetTop = J.Num(d, "widget_top");
            }
            catch (Exception)
            {
                // No file yet, or one that cannot be read. The defaults stand
            }
            return s;
        }

        public void Save()
        {
            try
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["widget_visible"] = WidgetVisible;
                d["widget_tools"] = WidgetTools.ToArray();
                d["widget_left"] = WidgetLeft;
                d["widget_top"] = WidgetTop;
                Directory.CreateDirectory(StateDir);
                File.WriteAllText(FilePath, new JavaScriptSerializer().Serialize(d), new UTF8Encoding(false));
            }
            catch (Exception)
            {
                // A setting that could not be saved only falls back to its default at the next start
            }
        }
    }

    // Runs acm. The app never reads usage itself
    static class AcmRunner
    {
        public sealed class Result
        {
            public bool Ok;
            public string Output;
            public string Error;
        }

        public static string AcmPath
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".local", "bin", "acm.cmd"); }
        }

        // args are words this app defines, so they need no quoting
        public static Result Run(string args, int timeoutSeconds)
        {
            Result result = new Result();
            if (!File.Exists(AcmPath))
            {
                result.Error = "Could not run acm: " + AcmPath;
                return result;
            }
            ProcessStartInfo info = new ProcessStartInfo();
            // acm.cmd is a batch file. With /s, cmd.exe drops the outer quotes and runs the rest as written
            info.FileName = Environment.GetEnvironmentVariable("ComSpec") ?? "cmd.exe";
            info.Arguments = "/d /s /c \"\"" + AcmPath + "\" " + args + "\"";
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            info.StandardOutputEncoding = Encoding.UTF8;
            info.StandardErrorEncoding = Encoding.UTF8;
            // An app started at login may not have ~\.local\bin on PATH, where claude lives
            info.EnvironmentVariables["PATH"] = Path.GetDirectoryName(AcmPath) + ";" + Environment.GetEnvironmentVariable("PATH");
            info.EnvironmentVariables.Remove("CLAUDE_CONFIG_DIR");
            try
            {
                using (Process process = Process.Start(info))
                {
                    Task<string> output = process.StandardOutput.ReadToEndAsync();
                    Task<string> error = process.StandardError.ReadToEndAsync();
                    // If acm hangs, loading never clears and the next refresh never comes. Stop it after the timeout
                    if (!process.WaitForExit(timeoutSeconds * 1000))
                    {
                        KillTree(process.Id);
                        result.Error = "acm " + args + " did not finish within " + timeoutSeconds + "s and was stopped";
                        return result;
                    }
                    process.WaitForExit();
                    if (process.ExitCode != 0)
                    {
                        string text = (error.Result ?? "").Trim();
                        result.Error = text.Length == 0 ? "acm exited with code " + process.ExitCode : text;
                        return result;
                    }
                    result.Ok = true;
                    result.Output = output.Result;
                    return result;
                }
            }
            catch (Exception e)
            {
                result.Error = "Could not run acm: " + e.Message;
                return result;
            }
        }

        // cmd.exe started Python, which may have started claude. Stopping cmd.exe alone would leave them running
        static void KillTree(int pid)
        {
            try
            {
                ProcessStartInfo info = new ProcessStartInfo("taskkill.exe", "/T /F /PID " + pid);
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                using (Process kill = Process.Start(info))
                {
                    kill.WaitForExit(10000);
                }
            }
            catch (Exception)
            {
                // Nothing more to try. The process stays until it ends on its own
            }
        }
    }

    // The tray window and the floating widget share this one state. Everything here runs on the UI thread
    sealed class Store
    {
        public Snapshot Snapshot;
        public string Error;
        // Something this app itself could not do, such as changing the login item. A refresh from acm does not clear it.
        // Pressing Refresh does
        public string Fault;
        public bool Loading;
        public readonly Settings Settings;
        // Raised after the snapshot, the error, the loading mark, or a setting changed
        public event Action Changed;

        DispatcherTimer timer;
        // A refresh a person asked for while another call was running. It runs as soon as that call ends
        bool pollWaiting;

        public Store(Settings settings)
        {
            Settings = settings;
        }

        public void Start()
        {
            Refresh(false);
            timer = new DispatcherTimer();
            timer.Interval = TimeSpan.FromSeconds(30);
            timer.Tick += delegate { Refresh(false); };
            timer.Start();
        }

        void Raise()
        {
            Action handler = Changed;
            if (handler != null) handler();
        }

        // poll is for a refresh a person asked for. acm then reads usage for every account before it answers, which takes
        // a few seconds, and up to its own poll timeout if a tool hangs. The timer leaves polling to acm's background schedule
        public async void Refresh(bool poll)
        {
            if (poll) Fault = null;
            if (Loading)
            {
                if (poll) pollWaiting = true;
                return;
            }
            Loading = true;
            Raise();
            AcmRunner.Result result = await Task.Run(() => poll ? AcmRunner.Run("status --json --poll", 120) : AcmRunner.Run("status --json", 60));
            Loading = false;
            if (result.Ok)
            {
                try
                {
                    Snapshot = Snapshot.Parse(result.Output);
                    Error = null;
                }
                catch (Exception e)
                {
                    Error = "Could not parse acm output: " + e.Message;
                }
            }
            else
            {
                Error = result.Error;
            }
            Raise();
            if (pollWaiting)
            {
                pollWaiting = false;
                Refresh(true);
            }
        }

        public async void SetMode(string mode)
        {
            AcmRunner.Result result = await Task.Run(() => AcmRunner.Run("mode " + (mode == "rr" ? "rr" : "usage"), 60));
            if (!result.Ok) Fault = result.Error;
            Refresh(false);
        }

        public void Fail(string message)
        {
            Fault = message;
            Raise();
        }

        public bool WidgetVisible
        {
            get { return Settings.WidgetVisible; }
            set
            {
                if (Settings.WidgetVisible == value) return;
                Settings.WidgetVisible = value;
                Settings.Save();
                Raise();
            }
        }

        // Turn a tool on or off in the widget. The last one stays on so the widget is never empty. To hide the whole widget, turn off "Floating widget"
        public void SetWidget(string tool, bool on)
        {
            if (Snapshot == null) return;
            List<string> tools = Snapshot.WidgetList(Settings.WidgetTools);
            if (on && !tools.Contains(tool)) tools.Add(tool);
            if (!on) tools.Remove(tool);
            if (tools.Count == 0) return;
            Settings.WidgetTools = tools;
            Settings.Save();
            Raise();
        }
    }
}
