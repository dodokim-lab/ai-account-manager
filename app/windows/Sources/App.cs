using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Microsoft.Win32;

// Shown by Windows in the file properties and in the list of startup apps. The version follows VERSION in bin/acm
[assembly: System.Reflection.AssemblyTitle("ACM")]
[assembly: System.Reflection.AssemblyProduct("AI Account Manager")]
[assembly: System.Reflection.AssemblyVersion("0.3.0.0")]

// The tray app for Windows: an icon in the notification area that opens the account window, and the floating widget.
//
//   ACM.exe                          Start the app, or open the window of the one that is already running
//   ACM.exe --quit                   Ask the running app to quit, and wait until it has
//   ACM.exe --write-icon <file>      Write the logo as an .ico file. build.ps1 uses it for the icon of ACM.exe
//   ACM.exe --render <json> <folder> [--dark]
//                                    Draw the window and the widget from a saved `acm status --json` into panel.png and widget.png,
//                                    without running acm or touching any setting
namespace Acm
{
    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            try
            {
                if (args.Length == 2 && args[0] == "--write-icon")
                {
                    File.WriteAllBytes(args[1], Logo.IcoFile());
                    return 0;
                }
                if (args.Length >= 3 && args[0] == "--render")
                {
                    Render.Run(args[1], args[2], Array.IndexOf(args, "--dark") >= 0);
                    return 0;
                }
                if (args.Length == 1 && args[0] == "--quit")
                {
                    Instance.Quit();
                    return 0;
                }
                if (args.Length > 0)
                {
                    Console.Error.WriteLine("Unknown arguments. See the top of App.cs for what ACM.exe takes");
                    return 2;
                }
            }
            catch (Exception e)
            {
                Console.Error.WriteLine(e.Message);
                return 1;
            }
            return TrayApp.Run();
        }
    }

    // One app runs for each place ACM.exe is installed. The names below carry that place, so a copy built into another
    // folder, such as a test install, neither blocks nor quits the installed one
    static class Instance
    {
        static string Key(string kind)
        {
            string path = System.Reflection.Assembly.GetExecutingAssembly().Location.ToLowerInvariant();
            using (MD5 md5 = MD5.Create())
            {
                return "Local\\AcmTrayApp." + kind + "." + BitConverter.ToString(md5.ComputeHash(Encoding.UTF8.GetBytes(path))).Replace("-", "");
            }
        }

        static Mutex running;

        [DllImport("user32.dll")]
        static extern bool AllowSetForegroundWindow(int process);

        // false if another copy from the same place is running. That copy is then asked to open its window
        public static bool Claim(Action show, Action quit, Dispatcher dispatcher)
        {
            bool first;
            running = new Mutex(true, Key("Running"), out first);
            if (!first)
            {
                // This copy was just started by the user, so Windows lets it come to the front. It passes that right on,
                // or the window of the running copy would open behind the others without the focus
                AllowSetForegroundWindow(-1);
                EventWaitHandle other;
                if (EventWaitHandle.TryOpenExisting(Key("Show"), out other)) other.Set();
                return false;
            }
            EventWaitHandle showEvent = new EventWaitHandle(false, EventResetMode.AutoReset, Key("Show"));
            EventWaitHandle quitEvent = new EventWaitHandle(false, EventResetMode.AutoReset, Key("Quit"));
            Thread listener = new Thread(delegate()
            {
                while (true)
                {
                    int which = WaitHandle.WaitAny(new WaitHandle[] { showEvent, quitEvent });
                    dispatcher.BeginInvoke(which == 0 ? show : quit);
                    if (which == 1) return;
                }
            });
            listener.IsBackground = true;
            listener.Start();
            return true;
        }

        public static void Release()
        {
            if (running == null) return;
            running.ReleaseMutex();
            running.Dispose();
            running = null;
        }

        // Asks the running copy to quit and waits up to ten seconds for it. install.ps1 calls this before it replaces ACM.exe
        public static void Quit()
        {
            EventWaitHandle quit;
            if (!EventWaitHandle.TryOpenExisting(Key("Quit"), out quit)) return;
            quit.Set();
            for (int i = 0; i < 100; i++)
            {
                Mutex still;
                if (!Mutex.TryOpenExisting(Key("Running"), out still)) return;
                still.Dispose();
                Thread.Sleep(100);
            }
        }
    }

    // Start at sign-in, through the Run key of the signed-in user
    static class LoginItem
    {
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        const string Name = "ACM";

        static string Command
        {
            get { return "\"" + System.Reflection.Assembly.GetExecutingAssembly().Location + "\""; }
        }

        public static bool Enabled
        {
            get
            {
                try
                {
                    using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunKey))
                    {
                        return key != null && string.Equals(key.GetValue(Name) as string, Command, StringComparison.OrdinalIgnoreCase);
                    }
                }
                catch (Exception)
                {
                    return false;
                }
            }
        }

        public static void Set(bool on)
        {
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RunKey))
            {
                if (on) key.SetValue(Name, Command);
                else key.DeleteValue(Name, false);
            }
        }
    }

    static class TrayApp
    {
        [DllImport("user32.dll")]
        static extern bool DestroyIcon(IntPtr icon);

        public static int Run()
        {
            Application app = new Application();
            app.ShutdownMode = ShutdownMode.OnExplicitShutdown;
            Store store = new Store(Settings.Load());
            PanelWindow panel = null;

            PanelActions actions = new PanelActions();
            actions.Quit = delegate { app.Shutdown(); };
            actions.LoginItem = delegate { return LoginItem.Enabled; };
            actions.SetLoginItem = delegate(bool on)
            {
                try
                {
                    LoginItem.Set(on);
                    store.Fail(null);
                }
                catch (Exception e)
                {
                    store.Fail("Could not change the login item: " + e.Message);
                }
            };
            actions.NewSession = delegate(string tool) { NewSession(panel, tool); };
            panel = new PanelWindow(store, actions);

            if (!Instance.Claim(panel.Open, app.Shutdown, app.Dispatcher)) return 0;

            // A failure while drawing must not take the tray icon away. The window shows it the next time it is drawn.
            // Drawing again from here could fail the same way, so this only keeps the message
            app.DispatcherUnhandledException += delegate(object sender, DispatcherUnhandledExceptionEventArgs e)
            {
                e.Handled = true;
                store.Fault = "The tray app hit an error: " + e.Exception.Message;
            };

            WidgetWindow widget = new WidgetWindow(store);
            System.Windows.Forms.NotifyIcon tray = new System.Windows.Forms.NotifyIcon();
            IntPtr iconHandle;
            tray.Icon = TrayIcon(out iconHandle);
            // The icon is only the logo. Usage means something only with the account cards around it
            tray.Text = "AI Account Manager";
            System.Windows.Forms.ContextMenuStrip menu = new System.Windows.Forms.ContextMenuStrip();
            menu.Items.Add("Open", null, delegate { panel.Open(); });
            menu.Items.Add("Refresh", null, delegate { store.Refresh(true); });
            System.Windows.Forms.ToolStripMenuItem floating = new System.Windows.Forms.ToolStripMenuItem("Floating widget");
            floating.Click += delegate { store.WidgetVisible = !store.WidgetVisible; };
            menu.Items.Add(floating);
            menu.Items.Add(new System.Windows.Forms.ToolStripSeparator());
            menu.Items.Add("Quit", null, delegate { app.Shutdown(); });
            menu.Opening += delegate { floating.Checked = store.WidgetVisible; };
            tray.ContextMenuStrip = menu;
            tray.MouseClick += delegate(object sender, System.Windows.Forms.MouseEventArgs e)
            {
                if (e.Button == System.Windows.Forms.MouseButtons.Left) panel.Toggle();
            };
            tray.Visible = true;

            app.Exit += delegate
            {
                // Without this the icon stays in the tray until the pointer passes over it
                tray.Visible = false;
                tray.Dispose();
                DestroyIcon(iconHandle);
                Instance.Release();
            };

            store.Start();
            widget.Apply();
            return app.Run();
        }

        // The logo at the size the notification area draws icons, which grows with the display scale
        static System.Drawing.Icon TrayIcon(out IntPtr handle)
        {
            int size = System.Windows.Forms.SystemInformation.SmallIconSize.Width;
            byte[] pixels = Logo.Pixels(size);
            using (System.Drawing.Bitmap bitmap = new System.Drawing.Bitmap(size, size, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
            {
                System.Drawing.Imaging.BitmapData data = bitmap.LockBits(new System.Drawing.Rectangle(0, 0, size, size),
                    System.Drawing.Imaging.ImageLockMode.WriteOnly, System.Drawing.Imaging.PixelFormat.Format32bppArgb);
                Marshal.Copy(pixels, 0, data.Scan0, pixels.Length);
                bitmap.UnlockBits(data);
                handle = bitmap.GetHicon();
                return System.Drawing.Icon.FromHandle(handle);
            }
        }

        // Once a folder is picked, start acm with that tool in a new PowerShell window there
        static void NewSession(PanelWindow panel, string tool)
        {
            string folder;
            using (System.Windows.Forms.FolderBrowserDialog dialog = new System.Windows.Forms.FolderBrowserDialog())
            {
                dialog.Description = "Open a " + ToolInfo.Name(tool) + " session in this folder";
                dialog.SelectedPath = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                dialog.ShowNewFolderButton = false;
                panel.KeepOpen = true;
                System.Windows.Forms.DialogResult result = dialog.ShowDialog();
                panel.KeepOpen = false;
                panel.Close2();
                if (result != System.Windows.Forms.DialogResult.OK || !Directory.Exists(dialog.SelectedPath)) return;
                folder = dialog.SelectedPath;
            }
            // The folder is handed over as the working folder, never typed into the shell. The command holds only the acm path
            // and a tool name this app defines. It loads the same functions acm setup puts in the profile, which call acm
            // without cmd.exe in between
            string acm = AcmRunner.AcmPath.Replace("'", "''");
            string command = "Invoke-Expression ((& '" + acm + "' shell-init --powershell) -join [char]10); " + (tool == "codex" ? "codex" : "claude");
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = OnPath("pwsh.exe") ? "pwsh.exe" : "powershell.exe";
            info.Arguments = "-NoExit -Command \"" + command + "\"";
            info.WorkingDirectory = folder;
            info.UseShellExecute = true;
            try
            {
                Process.Start(info);
            }
            catch (Exception)
            {
                System.Media.SystemSounds.Beep.Play();
            }
        }

        static bool OnPath(string file)
        {
            foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            {
                try
                {
                    if (dir.Trim().Length > 0 && File.Exists(Path.Combine(dir.Trim(), file))) return true;
                }
                catch (Exception)
                {
                }
            }
            return false;
        }
    }

    // Draws the window and the widget into pictures from a saved snapshot. Used to check a change by eye and for the docs
    static class Render
    {
        public static void Run(string jsonFile, string folder, bool dark)
        {
            Snapshot snap = Snapshot.Parse(File.ReadAllText(jsonFile, Encoding.UTF8));
            // Times in the pictures are counted from when the snapshot was made, not from now
            Fmt.FixedNow = snap.GeneratedAt;
            Settings settings = new Settings();
            settings.WidgetTools = new List<string>(snap.Tools);
            Store store = new Store(settings);
            store.Snapshot = snap;
            PanelActions actions = new PanelActions();
            actions.Quit = delegate { };
            actions.NewSession = delegate(string tool) { };
            actions.LoginItem = delegate { return false; };
            actions.SetLoginItem = delegate(bool on) { };

            Theme theme = dark ? Theme.MakeDark() : Theme.Light();
            Border plate = Ui.Box(theme.Window, theme.Edge, 10, new Thickness(14), PanelView.Build(store, theme, actions));
            Directory.CreateDirectory(folder);
            Save(Backdrop(plate, dark), Path.Combine(folder, "panel.png"));
            Save(Backdrop(WidgetView.Plate(store, Theme.Hud()), dark), Path.Combine(folder, "widget.png"));
        }

        // A desktop-like color behind the plate, so its edge and corners show in the picture
        static FrameworkElement Backdrop(FrameworkElement plate, bool dark)
        {
            Border back = new Border();
            back.Background = Theme.Solid(dark ? Color.FromRgb(0x18, 0x2A, 0x3A) : Color.FromRgb(0x6F, 0x9B, 0xC4), 1);
            back.Padding = new Thickness(16);
            back.Child = plate;
            back.UseLayoutRounding = true;
            TextOptions.SetTextFormattingMode(back, TextFormattingMode.Display);
            return back;
        }

        static void Save(FrameworkElement element, string file)
        {
            element.Measure(new Size(double.PositiveInfinity, double.PositiveInfinity));
            element.Arrange(new Rect(element.DesiredSize));
            element.UpdateLayout();
            // Twice the size, so small text stays readable
            RenderTargetBitmap bitmap = new RenderTargetBitmap((int)Math.Ceiling(element.ActualWidth * 2), (int)Math.Ceiling(element.ActualHeight * 2),
                                                               192, 192, PixelFormats.Pbgra32);
            bitmap.Render(element);
            PngBitmapEncoder encoder = new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using (FileStream stream = File.Create(file))
            {
                encoder.Save(stream);
            }
        }
    }
}
