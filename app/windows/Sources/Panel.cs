using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Threading;

// The window that opens from the tray icon: account cards grouped by tool, the running sessions, and a few switches.
namespace Acm
{
    // What the tray window asks the app to do
    sealed class PanelActions
    {
        public Action<string> NewSession;
        public Action Quit;
        public Func<bool> LoginItem;
        public Action<bool> SetLoginItem;
    }

    static class PanelView
    {
        public const double Width = 400;
        // Room inside an account card: the window, less the tool group's padding and border and the card's padding
        const double CardInner = Width - 2 * 10 - 2 - 2 * 8;

        public static FrameworkElement Build(Store store, Theme theme, PanelActions actions)
        {
            StackPanel body = Ui.Column(10);
            body.Width = Width;
            Ui.Add(body, 10, Header(store, theme));
            foreach (string problem in new string[] { store.Error, store.Fault })
            {
                if (problem == null) continue;
                TextBlock error = Ui.Text(problem, 11.5, theme.Red);
                error.TextWrapping = TextWrapping.Wrap;
                Ui.Add(body, 10, error);
            }
            Snapshot snap = store.Snapshot;
            if (snap != null)
            {
                // Each tool sits in a border of its own color. The widget checkbox appears only when there is more than one tool
                List<string> inWidget = snap.WidgetList(store.Settings.WidgetTools);
                foreach (string tool in snap.Tools)
                {
                    string name = tool;
                    bool showsFiveHour = snap.ShowsFiveHour(tool);
                    StackPanel cards = Ui.Column(8);
                    foreach (Account account in snap.AccountsOf(tool)) Ui.Add(cards, 8, AccountCard(theme, account, showsFiveHour));
                    CheckBox widget = null;
                    if (snap.Tools.Count > 1)
                    {
                        bool last = inWidget.Count == 1 && inWidget[0] == tool;
                        widget = Ui.Check(theme, "Show in widget", inWidget.Contains(tool), !last, delegate(bool on) { store.SetWidget(name, on); });
                        ToolTipService.SetShowOnDisabled(widget, true);
                        Ui.Tip(widget, last ? "The widget needs at least one tool. To hide the widget, turn off Floating widget below."
                                            : "Show " + ToolInfo.Name(tool) + " accounts in the floating widget");
                    }
                    Ui.Add(body, 10, ToolGroup(theme, tool, snap.NextFor(tool), widget, cards));
                }
                if (snap.Antigravity != null && snap.Antigravity.Groups.Count > 0)
                {
                    Ui.Add(body, 10, ToolGroup(theme, "antigravity", null, null, AntigravityCard(theme, snap.Antigravity)));
                }
                Ui.Add(body, 10, Divider(theme));
                Ui.Add(body, 10, Sessions(theme, snap));
                Ui.Add(body, 10, Divider(theme));
                Ui.Add(body, 10, Footer(store, theme, snap, actions));
            }
            else if (store.Error == null)
            {
                TextBlock waiting = Ui.Text("Reading acm…", 12, theme.Secondary);
                waiting.HorizontalAlignment = HorizontalAlignment.Center;
                Ui.Add(body, 10, waiting);
            }
            return body;
        }

        static FrameworkElement Header(Store store, Theme theme)
        {
            TextBlock glyph = Ui.Text(store.Loading ? "" : "", 13, theme.Text);
            glyph.FontFamily = Ui.Icons;
            Border refresh = Ui.Tip(Ui.Button(theme, glyph, delegate { store.Refresh(true); }, false), "Refresh");
            return Ui.Split(Ui.Row(8, Logo.Element(22), Ui.Bold("AI Account Manager", 14, theme.Text)), refresh);
        }

        static FrameworkElement Divider(Theme theme)
        {
            Border line = new Border();
            line.Height = 1;
            line.Background = theme.Track;
            return line;
        }

        // A tool group. The top row has the logo and name and whether the tool shows in the widget, then the tool's next pick.
        // The account cards sit inside a border in the tool's color
        static FrameworkElement ToolGroup(Theme theme, string tool, Next next, CheckBox widget, UIElement content)
        {
            Color color = Theme.ToolColor(tool);
            StackPanel inner = Ui.Column(8);
            Ui.Add(inner, 8, Ui.Split(Ui.Row(8, Ui.ToolLogo(tool, 22), Ui.Bold(ToolInfo.Name(tool), 13, theme.Text)), widget));
            if (next != null)
            {
                // On the checkbox row it would be cut off. On its own row it can use the full box width
                TextBlock line = Ui.Text("Next session → " + next.Label + "  (" + next.Why + ")", 11, theme.Secondary);
                line.TextWrapping = TextWrapping.Wrap;
                line.Margin = new Thickness(0, -3, 0, 0);
                Ui.Add(inner, 8, line);
            }
            Ui.Add(inner, 8, content);
            return Ui.Box(Theme.Solid(color, 0.08), Theme.Solid(color, 0.6), 12, new Thickness(10), inner);
        }

        static FrameworkElement AccountCard(Theme theme, Account account, bool showsFiveHour)
        {
            TextBlock label = Ui.Bold(account.Label, 13, theme.Text);
            label.TextTrimming = TextTrimming.CharacterEllipsis;
            label.MaxWidth = 130;
            StackPanel left = Ui.Row(6, label);
            TextBlock email = Ui.Text(account.Email ?? "Not signed in", 11.5, theme.Secondary);
            email.TextTrimming = TextTrimming.CharacterEllipsis;
            Ui.Add(left, 6, email);
            if (account.Plan != null) Ui.Add(left, 6, Ui.Tag(Fmt.Plan(account.Plan), 10.5, theme.Secondary, theme.Track, null));
            if (account.Reserved) Ui.Add(left, 6, Ui.ReserveTag(theme, account.ReserveHeld, false));

            StackPanel right = Ui.Row(6);
            right.Margin = new Thickness(8, 0, 0, 0);
            if (account.Exhausted)
            {
                Border limit = Ui.Tag(account.Denied ? "Unavailable" : "Near limit", 10.5, Brushes.White, Theme.Solid(Theme.GaugeRed, 1), null);
                Ui.Add(right, 6, Ui.Tip(limit, account.Denied ? "Codex reported it as unavailable for now, so it is left out of automatic picks"
                                                             : "Over the limit threshold, so it is left out of automatic picks"));
            }
            Ui.Add(right, 6, Ui.Text(account.Sessions + " session" + (account.Sessions == 1 ? "" : "s"), 11.5, theme.Secondary));

            // The email gives way first, so the tags and the session count always fit on the row
            Size open = new Size(double.PositiveInfinity, double.PositiveInfinity);
            left.Measure(open);
            right.Measure(open);
            double over = left.DesiredSize.Width + right.DesiredSize.Width - CardInner;
            if (over > 0) email.MaxWidth = Math.Max(20, email.DesiredSize.Width - over);
            StackPanel card = Ui.Column(4, Ui.Split(left, right));
            left.ClipToBounds = true;
            if (account.LoggedIn)
            {
                if (showsFiveHour)
                {
                    // If usage has not been read yet, the reason for a missing 5h window is unknown, so do not assume Ultra
                    string empty = account.UpdatedAt == null ? "Not read yet"
                        : account.Tool == "codex" ? "No 5-hour window on this plan" : "No limit · verified Ultra account";
                    Ui.Add(card, 4, UsageBar(theme, Fmt.FiveHour, account.FiveHour, empty, 42));
                }
                Ui.Add(card, 4, UsageBar(theme, account.SevenDay.Name ?? Fmt.Week, account.SevenDay, "", 42));
                foreach (UsageWindow extra in account.Extra) Ui.Add(card, 4, UsageBar(theme, extra.Name ?? "?", extra, "", 42));
                foreach (Scoped scoped in account.Scoped) Ui.Add(card, 4, UsageBar(theme, scoped.Short, scoped.Window, "", 42));
                Ui.Add(card, 4, ReadLine(theme, account.UpdatedAt, account.Source ?? "", account.PollNote));
            }
            else
            {
                TextBlock hint = Ui.Text(ToolInfo.LoginHint(account), 11.5, theme.Secondary);
                hint.FontFamily = Ui.Mono;
                Ui.Add(card, 4, hint);
            }
            Border box = Ui.Box(theme.Card, null, 8, new Thickness(8), card);
            box.Opacity = account.LoggedIn ? 1 : 0.6;
            return box;
        }

        // When the usage was read and from where, and what went wrong with the last read
        static FrameworkElement ReadLine(Theme theme, double? updatedAt, string source, string note)
        {
            StackPanel line = Ui.Row(4);
            if (updatedAt != null) Ui.Add(line, 4, Ui.Text(Fmt.Duration(Fmt.Now - updatedAt.Value) + " ago · " + source, 10.5, theme.Secondary));
            if (note != null)
            {
                TextBlock warning = Ui.Text("· " + note, 10.5, theme.Orange);
                warning.TextTrimming = TextTrimming.CharacterEllipsis;
                warning.MaxWidth = 250;
                Ui.Add(line, 4, Ui.Tip(warning, note));
            }
            return line;
        }

        // Antigravity usage. agy holds one account, so there is no email, session count, or pick
        static FrameworkElement AntigravityCard(Theme theme, Antigravity usage)
        {
            StackPanel card = Ui.Column(4, Ui.Text("Usage only · acm does not start or pick it", 11.5, theme.Secondary));
            // Group names such as "Claude and GPT" need more room than 5h or Week
            foreach (UsageWindow group in usage.Groups) Ui.Add(card, 4, UsageBar(theme, group.Name ?? "?", group, "", 92));
            Ui.Add(card, 4, ReadLine(theme, usage.UpdatedAt, "agy", usage.PollNote));
            return Ui.Box(theme.Card, null, 8, new Thickness(8), card);
        }

        // window is null when the account has no limit for it, as with the 5h of a verified Ultra account. Then empty says why
        static FrameworkElement UsageBar(Theme theme, string title, UsageWindow window, string empty, double titleWidth)
        {
            DockPanel bar = new DockPanel();
            TextBlock name = Ui.Text(title, 11.5, theme.Text);
            name.TextTrimming = TextTrimming.CharacterEllipsis;
            Border nameCell = Ui.Cell(titleWidth, HorizontalAlignment.Left, name);
            DockPanel.SetDock(nameCell, Dock.Left);
            bar.Children.Add(nameCell);
            if (window == null)
            {
                TextBlock none = Ui.Text(empty, 11.5, theme.Secondary);
                none.Margin = new Thickness(6, 0, 0, 0);
                bar.Children.Add(none);
                return bar;
            }
            Border reset = Ui.Cell(100, HorizontalAlignment.Right, Ui.Text(Fmt.ResetIn(window.ResetsAt), 10.5, theme.Secondary));
            DockPanel.SetDock(reset, Dock.Right);
            bar.Children.Add(reset);
            Border pct = Ui.Cell(38, HorizontalAlignment.Right, Ui.Bold(Fmt.Percent(window.Pct), 11.5, theme.Level(window.Pct)));
            DockPanel.SetDock(pct, Dock.Right);
            bar.Children.Add(pct);
            FrameworkElement gauge = Ui.Gauge(window.Pct, 8, theme.Track);
            gauge.Margin = new Thickness(6, 0, 0, 0);
            bar.Children.Add(gauge);
            return bar;
        }

        static FrameworkElement Sessions(Theme theme, Snapshot snap)
        {
            StackPanel rows = Ui.Column(3);
            foreach (Session session in snap.Sessions)
            {
                StackPanel left = Ui.Row(6);
                if (snap.Tools.Count > 1) Ui.Add(left, 6, Ui.Cell(40, HorizontalAlignment.Left, Ui.Text(ToolInfo.Name(session.Tool), 10.5, theme.Secondary)));
                TextBlock label = Ui.Text(session.Label ?? "?", 10.5, theme.Text);
                label.FontFamily = Ui.Mono;
                Ui.Add(left, 6, Ui.Box(theme.Track, null, 3, new Thickness(4, 0, 4, 0), label));
                // acm does not report a session's folder on Windows, so the row goes without it
                if (session.Cwd != null)
                {
                    TextBlock folder = Ui.Text(Fmt.Folder(session.Cwd), 11.5, theme.Text);
                    folder.TextTrimming = TextTrimming.CharacterEllipsis;
                    folder.MaxWidth = 190;
                    Ui.Add(left, 6, folder);
                }
                StackPanel right = Ui.Row(6);
                if (session.Via != "acm") Ui.Add(right, 6, Ui.Tip(Ui.Text(session.Via, 10.5, theme.Orange), "Session started without acm"));
                Ui.Add(right, 6, Ui.Text(Fmt.Duration(session.ElapsedS), 10.5, theme.Secondary));
                Ui.Add(rows, 3, Ui.Split(left, right));
            }
            ScrollViewer scroll = new ScrollViewer();
            scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            scroll.MaxHeight = 220;
            scroll.Content = rows;
            int count = snap.Sessions.Count;
            return Ui.Column(4, Ui.Bold(count + " running session" + (count == 1 ? "" : "s"), 12.5, theme.Text), scroll);
        }

        static FrameworkElement Footer(Store store, Theme theme, Snapshot snap, PanelActions actions)
        {
            StackPanel modes = Ui.Row(0, Segment(store, theme, snap, "Usage", "usage"), Segment(store, theme, snap, "Round robin", "rr"));
            Border picker = Ui.Box(theme.Track, null, 6, new Thickness(2), modes);
            picker.VerticalAlignment = VerticalAlignment.Center;

            Border session;
            if (snap.Tools.Count > 1)
            {
                ContextMenu menu = new ContextMenu();
                foreach (string tool in snap.Tools)
                {
                    string name = tool;
                    MenuItem item = new MenuItem();
                    item.Header = ToolInfo.Name(tool) + " session…";
                    item.Click += delegate { actions.NewSession(name); };
                    menu.Items.Add(item);
                }
                session = null;
                session = Ui.TextButton(theme, "New Session…", delegate
                {
                    menu.PlacementTarget = session;
                    menu.IsOpen = true;
                });
            }
            else
            {
                string only = snap.Tools[0];
                session = Ui.TextButton(theme, "New Session…", delegate { actions.NewSession(only); });
            }

            CheckBox login = Ui.Check(theme, "Launch at login", actions.LoginItem(), true, actions.SetLoginItem);
            CheckBox widget = Ui.Check(theme, "Floating widget", store.Settings.WidgetVisible, true, delegate(bool on) { store.WidgetVisible = on; });
            StackPanel right = Ui.Row(8, Ui.Text("Updated " + Fmt.Clock(snap.GeneratedAt), 10.5, theme.Secondary),
                                      Ui.TextButton(theme, "Quit", actions.Quit));
            return Ui.Column(8, Ui.Split(Ui.Row(8, Ui.Text("Mode", 11.5, theme.Text), picker), Right(session)),
                             Ui.Split(Ui.Row(12, login, widget), Right(right)));
        }

        static FrameworkElement Right(FrameworkElement element)
        {
            element.HorizontalAlignment = HorizontalAlignment.Right;
            return element;
        }

        // One half of the selection mode switch
        static FrameworkElement Segment(Store store, Theme theme, Snapshot snap, string title, string mode)
        {
            bool chosen = snap.Mode == mode;
            Border segment = new Border();
            segment.CornerRadius = new CornerRadius(4);
            segment.Padding = new Thickness(10, 2, 10, 3);
            segment.Background = chosen ? (theme.Dark ? Theme.Solid(Colors.White, 0.28) : Brushes.White) : Brushes.Transparent;
            segment.Child = Ui.Text(title, 11.5, theme.Text);
            if (!chosen)
            {
                segment.Cursor = Cursors.Hand;
                segment.MouseLeftButtonUp += delegate { store.SetMode(mode); };
            }
            return segment;
        }
    }

    // Opens beside the taskbar corner that holds the tray, and closes when another window is clicked
    sealed class PanelWindow : Window
    {
        // Room around the plate for its shadow
        const double Shadow = 14;

        readonly Store store;
        readonly PanelActions actions;
        readonly Border plate = new Border();
        readonly ScrollViewer scroller = new ScrollViewer();

        // When the window last closed. A click on the tray icon first takes the focus away, which closes the window,
        // and only then arrives. Without this the same click would open it again
        public DateTime ClosedAt = DateTime.MinValue;
        // Set while a dialog of this app is open, so losing the focus to it does not close the window under it
        public bool KeepOpen;

        // Windows does not always hand the focus to a window that asks for it, as when a full-screen or admin window is in front.
        // A window that never had the focus never loses it either, so this timer closes it on a click anywhere outside it
        readonly DispatcherTimer outside = new DispatcherTimer();

        [StructLayout(LayoutKind.Sequential)]
        struct NativeRect
        {
            public int Left, Top, Right, Bottom;
        }

        [DllImport("user32.dll")]
        static extern short GetAsyncKeyState(int key);

        [DllImport("user32.dll")]
        static extern bool GetWindowRect(IntPtr window, out NativeRect rect);

        void CloseOnClickOutside()
        {
            if (!IsVisible)
            {
                outside.Stop();
                return;
            }
            if (IsActive || KeepOpen) return;
            // Left and right mouse buttons
            if (GetAsyncKeyState(1) >= 0 && GetAsyncKeyState(2) >= 0) return;
            NativeRect rect;
            if (!GetWindowRect(new WindowInteropHelper(this).Handle, out rect)) return;
            System.Drawing.Point at = System.Windows.Forms.Cursor.Position;
            if (at.X < rect.Left || at.X >= rect.Right || at.Y < rect.Top || at.Y >= rect.Bottom) Close2();
        }

        public PanelWindow(Store store, PanelActions actions)
        {
            this.store = store;
            this.actions = actions;
            Title = "AI Account Manager";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ShowInTaskbar = false;
            Topmost = true;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.WidthAndHeight;
            WindowStartupLocation = WindowStartupLocation.Manual;
            UseLayoutRounding = true;
            TextOptions.SetTextFormattingMode(this, TextFormattingMode.Display);

            plate.CornerRadius = new CornerRadius(10);
            plate.BorderThickness = new Thickness(1);
            plate.Padding = new Thickness(14);
            plate.Margin = new Thickness(Shadow);
            DropShadowEffect shadow = new DropShadowEffect();
            shadow.BlurRadius = 16;
            shadow.ShadowDepth = 3;
            shadow.Direction = 270;
            shadow.Opacity = 0.35;
            plate.Effect = shadow;
            scroller.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            scroller.Focusable = false;
            plate.Child = scroller;
            Content = plate;

            Deactivated += delegate { if (!KeepOpen) Close2(); };
            outside.Interval = TimeSpan.FromMilliseconds(120);
            outside.Tick += delegate { CloseOnClickOutside(); };
            SizeChanged += delegate { Place(); };
            KeyDown += delegate(object sender, KeyEventArgs e) { if (e.Key == Key.Escape) Close2(); };
            store.Changed += delegate { if (IsVisible) Rebuild(); };
        }

        public void Toggle()
        {
            if (IsVisible) Close2();
            else if ((DateTime.UtcNow - ClosedAt).TotalMilliseconds > 300) Open();
        }

        public void Open()
        {
            Rebuild();
            Show();
            UpdateLayout();
            Place();
            Activate();
            outside.Start();
            store.Refresh(false);
        }

        // Hides the window. The app keeps one window for its whole run
        public void Close2()
        {
            if (!IsVisible) return;
            ClosedAt = DateTime.UtcNow;
            outside.Stop();
            Hide();
        }

        void Rebuild()
        {
            Theme theme = Theme.FromSystem();
            plate.Background = theme.Window;
            plate.BorderBrush = theme.Edge;
            scroller.Content = PanelView.Build(store, theme, actions);
        }

        // The tray sits on the main taskbar, so the window goes to that screen, into the corner the taskbar leaves free
        void Place()
        {
            PresentationSource source = PresentationSource.FromVisual(this);
            if (source == null || source.CompositionTarget == null) return;
            Matrix toUnits = source.CompositionTarget.TransformFromDevice;
            System.Windows.Forms.Screen screen = System.Windows.Forms.Screen.PrimaryScreen;
            Rect area = new Rect(screen.WorkingArea.Left * toUnits.M11, screen.WorkingArea.Top * toUnits.M22,
                                 screen.WorkingArea.Width * toUnits.M11, screen.WorkingArea.Height * toUnits.M22);
            // A long account list scrolls inside the window instead of running off the screen
            scroller.MaxHeight = Math.Max(200, area.Height - 2 * Shadow - 30);
            bool taskbarOnTop = screen.WorkingArea.Top > screen.Bounds.Top;
            bool taskbarOnLeft = screen.WorkingArea.Left > screen.Bounds.Left;
            // The shadow margin stays outside the plate, so the plate itself ends a few units from the edge
            Left = taskbarOnLeft ? area.Left - Shadow + 8 : area.Right - ActualWidth + Shadow - 8;
            Top = taskbarOnTop ? area.Top - Shadow + 8 : area.Bottom - ActualHeight + Shadow - 8;
        }
    }
}
