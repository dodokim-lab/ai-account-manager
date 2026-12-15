using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Shapes;

// A small usage window that floats on top. A header for each chosen tool and one row per account.
namespace Acm
{
    static class WidgetView
    {
        // Column widths. The header and the rows use the same values so the columns line up.
        // Name fits a nine-character name, the plan badge, and the Primary tag. Longer names get cut short
        const double Name = 150;
        const double Gauge = 48;
        // Fits "100%" on one line
        const double Pct = 38;
        // When the Week reset is less than a day away, it takes six characters, like "13h53m"
        const double Reset = 50;
        const double Inner = 4;
        const double Outer = 12;
        const double Marker = 11;

        public const double Radius = 14;

        // The dark plate with the rows on it
        public static Border Plate(Store store, Theme theme)
        {
            StackPanel body = Ui.Column(3);
            Snapshot snap = store.Snapshot;
            if (snap != null)
            {
                List<string> tools = snap.WidgetList(store.Settings.WidgetTools);
                StackPanel rows = Ui.Column(3);
                foreach (string tool in tools)
                {
                    bool showsFiveHour = snap.ShowsFiveHour(tool);
                    List<Scoped> scopes = snap.ScopeColumns(tool);
                    // Window lengths and per-model limits differ by tool, so each tool gets its own header
                    FrameworkElement header = Header(theme, snap.Tools.Count > 1 ? tool : null, showsFiveHour, snap.LongWindowName(tool), scopes);
                    if (tool != tools[0]) header.Margin = new Thickness(0, 5, 0, 0);
                    Ui.Add(rows, 3, header);
                    Next next = snap.NextFor(tool);
                    foreach (Account account in snap.AccountsOf(tool))
                    {
                        if (!account.LoggedIn) continue;
                        Ui.Add(rows, 3, Row(theme, account, next != null && next.Id == account.Id, showsFiveHour, scopes));
                    }
                }
                // If a new read fails, dim the last numbers and report the failure below
                rows.Opacity = store.Error == null ? 1 : 0.45;
                Ui.Add(body, 3, rows);
                if (store.Error != null)
                {
                    Ui.Add(body, 3, Ui.Tip(Ui.Text("⚠ Could not read acm. Showing the last values", 10.5, theme.Orange), store.Error));
                }
            }
            else
            {
                TextBlock waiting = Ui.Text(store.Error ?? "Reading acm…", 11.5, theme.Text);
                waiting.MaxWidth = 320;
                waiting.TextWrapping = TextWrapping.Wrap;
                Ui.Add(body, 3, waiting);
            }

            Border plate = new Border();
            // A little lighter at the top for a glassy look
            LinearGradientBrush fill = new LinearGradientBrush(Color.FromArgb(0xE6, 0x34, 0x34, 0x34), Color.FromArgb(0xE6, 0x1E, 0x1E, 0x1E), 90);
            fill.Freeze();
            plate.Background = fill;
            plate.BorderBrush = theme.Edge;
            plate.BorderThickness = new Thickness(1);
            plate.CornerRadius = new CornerRadius(Radius);
            plate.Padding = new Thickness(14, 10, 14, 10);
            plate.Child = body;
            return plate;
        }

        // The 5h, Week, and model name labels appear once in the header, not on every row.
        // tool is null when there is only one tool. With several, the name cell shows the tool logo and name
        static FrameworkElement Header(Theme theme, string tool, bool showsFiveHour, string longName, List<Scoped> scopes)
        {
            StackPanel name = Ui.Row(4);
            if (tool != null)
            {
                Ui.Add(name, 4, Ui.ToolLogo(tool, 12));
                Ui.Add(name, 4, Ui.Bold(ToolInfo.Name(tool), 10.5, theme.Secondary));
            }
            StackPanel header = Ui.Row(Outer, Ui.Cell(Name, HorizontalAlignment.Left, name));
            if (showsFiveHour) Ui.Add(header, Outer, HeaderColumn(theme, Fmt.FiveHour));
            Ui.Add(header, Outer, HeaderColumn(theme, longName));
            foreach (Scoped scope in scopes) Ui.Add(header, Outer, HeaderColumn(theme, scope.Short));
            return header;
        }

        static FrameworkElement HeaderColumn(Theme theme, string title)
        {
            TextBlock label = Ui.Text(title, 10.5, theme.Secondary);
            label.FontWeight = FontWeights.Medium;
            TextBlock reset = Ui.Text("Reset", 10.5, theme.Secondary);
            reset.FontWeight = FontWeights.Medium;
            return Ui.Row(Inner, Ui.Cell(Gauge + Inner + Pct, HorizontalAlignment.Left, label), Ui.Cell(Reset, HorizontalAlignment.Left, reset));
        }

        // showsFiveHour false means there is no 5h column. If true and this account has no 5-hour limit, the 5h cell shows "No limit".
        // scopes are the per-model columns from the header. If this account lacks that limit, the cell shows "–"
        static FrameworkElement Row(Theme theme, Account account, bool isNext, bool showsFiveHour, List<Scoped> scopes)
        {
            // A small triangle marks the next pick
            Polygon pick = null;
            if (isNext)
            {
                pick = new Polygon();
                pick.Points = new PointCollection { new Point(0, 0), new Point(5.5, 3.5), new Point(0, 7) };
                pick.Fill = theme.Text;
                pick.VerticalAlignment = VerticalAlignment.Center;
            }
            StackPanel name = Ui.Row(4, Ui.Cell(Marker, HorizontalAlignment.Left, pick));
            name.Children.Add(Ui.Bold(account.Label, 11.5, theme.Text));
            if (account.Plan != null)
            {
                // Outline only, so it is not mistaken for the filled Primary tag
                Ui.Add(name, 4, Ui.Tip(Ui.Tag(Fmt.Plan(account.Plan), 9, theme.Secondary, Brushes.Transparent, theme.Edge), "Plan: " + Fmt.Plan(account.Plan)));
            }
            if (account.Reserved) Ui.Add(name, 4, Ui.ReserveTag(theme, account.ReserveHeld, true));
            if (account.PollNote != null)
            {
                // A dot flags a problem with the usage poll. Hover to see the details
                Ellipse dot = new Ellipse();
                dot.Width = 6;
                dot.Height = 6;
                dot.Fill = theme.Orange;
                dot.VerticalAlignment = VerticalAlignment.Center;
                Ui.Add(name, 4, Ui.Tip(dot, account.PollNote));
            }
            Border nameCell = Ui.Cell(Name, HorizontalAlignment.Left, name);
            nameCell.ClipToBounds = true;

            StackPanel row = Ui.Row(Outer, nameCell);
            if (showsFiveHour)
            {
                if (account.UpdatedAt == null) Ui.Add(row, Outer, Cell(theme, account.FiveHour, "", "–", "Usage not read yet"));
                else if (account.Tool == "codex") Ui.Add(row, Outer, Cell(theme, account.FiveHour, "", "–", "This plan has no 5-hour window"));
                else Ui.Add(row, Outer, Cell(theme, account.FiveHour, "", "No limit",
                                             "This account has no 5-hour limit (verified Ultra account). Only the Week limit applies."));
            }
            Ui.Add(row, Outer, Cell(theme, account.SevenDay, account.Denied ? "Codex reported it as unavailable for now" : (account.SevenDay.Name ?? ""), "", ""));
            foreach (Scoped column in scopes)
            {
                Scoped mine = account.Scoped.Find(delegate(Scoped s) { return s.Name == column.Name; });
                // Whether a per-model limit counts for this pick is less visible here than on the account card, so hovering explains it
                string help = mine == null ? "" : mine.Applies ? mine.Name + " weekly limit. This pick counts it."
                    : mine.Name + " weekly limit. Picks do not count it, because it is for another model.";
                Ui.Add(row, Outer, Cell(theme, mine == null ? null : mine.Window, help, "–", "This account has no " + column.Name + " weekly limit"));
            }
            return row;
        }

        // A null window means the account lacks that limit, so empty shows in place of a gauge
        static FrameworkElement Cell(Theme theme, UsageWindow window, string help, string empty, string emptyHelp)
        {
            if (window == null)
            {
                // Takes the full width of the gauge, %, and reset cells so it lines up with the rows above and below
                return Ui.Tip(Ui.Cell(Gauge + Pct + Reset + Inner * 2, HorizontalAlignment.Left, Ui.Text(empty, 11.5, theme.Secondary)), emptyHelp);
            }
            StackPanel usage = Ui.Row(Inner, Ui.Cell(Gauge, HorizontalAlignment.Stretch, Ui.Gauge(window.Pct, 6, theme.Track)),
                                      Ui.Cell(Pct, HorizontalAlignment.Right, Ui.Bold(Fmt.Percent(window.Pct), 11.5, theme.Level(window.Pct))));
            // A transparent fill, so the tip shows over the gaps as well
            usage.Background = Brushes.Transparent;
            Border reset = Ui.Cell(Reset, HorizontalAlignment.Left, Ui.Text(Fmt.ShortDuration(window.ResetsAt), 11.5, theme.Secondary));
            reset.Background = Brushes.Transparent;
            return Ui.Row(Inner, Ui.Tip(usage, help), Ui.Tip(reset, "Time until reset"));
        }
    }

    sealed class WidgetWindow : Window
    {
        // Room around the plate for its shadow
        const double Shadow = 14;

        readonly Store store;
        readonly Grid root = new Grid();
        readonly Border close;
        bool placed;

        [DllImport("user32.dll")]
        static extern int GetWindowLong(IntPtr window, int index);

        [DllImport("user32.dll")]
        static extern int SetWindowLong(IntPtr window, int index, int value);

        public WidgetWindow(Store store)
        {
            this.store = store;
            Title = "ACM widget";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ShowInTaskbar = false;
            ShowActivated = false;
            Topmost = true;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.WidthAndHeight;
            WindowStartupLocation = WindowStartupLocation.Manual;
            UseLayoutRounding = true;
            TextOptions.SetTextFormattingMode(this, TextFormattingMode.Display);
            // Off the screen until the first layout tells how wide it is
            Left = -10000;
            Top = -10000;

            // Close button on the top right corner, shown while the pointer is over the widget. Turn it back on from the tray window
            TextBlock cross = Ui.Bold("✕", 8.5, Brushes.Black);
            cross.HorizontalAlignment = HorizontalAlignment.Center;
            close = new Border();
            close.Width = 16;
            close.Height = 16;
            close.CornerRadius = new CornerRadius(8);
            close.Background = Brushes.White;
            close.Child = cross;
            close.HorizontalAlignment = HorizontalAlignment.Right;
            close.VerticalAlignment = VerticalAlignment.Top;
            close.Margin = new Thickness(0, Shadow - 6, Shadow - 6, 0);
            close.Cursor = Cursors.Hand;
            close.Visibility = Visibility.Hidden;
            close.ToolTip = "Hide the widget. Turn it back on with Floating widget in the tray window";
            close.MouseLeftButtonDown += delegate(object sender, MouseButtonEventArgs e) { e.Handled = true; };
            close.MouseLeftButtonUp += delegate(object sender, MouseButtonEventArgs e)
            {
                e.Handled = true;
                store.WidgetVisible = false;
            };

            root.Background = Brushes.Transparent;
            root.MouseEnter += delegate { close.Visibility = Visibility.Visible; };
            root.MouseLeave += delegate { close.Visibility = Visibility.Hidden; };
            root.MouseLeftButtonDown += delegate
            {
                double left = Left, top = Top;
                try
                {
                    // Returns when the button is let go
                    DragMove();
                }
                catch (InvalidOperationException)
                {
                    return;
                }
                // A click that moved nothing leaves the widget in its corner
                if (Left == left && Top == top) return;
                store.Settings.WidgetLeft = Left;
                store.Settings.WidgetTop = Top;
                store.Settings.Save();
            };
            root.ContextMenuOpening += delegate { root.ContextMenu = Menu(); };
            root.ContextMenu = new ContextMenu();
            Content = root;

            SourceInitialized += delegate
            {
                // A tool window stays out of Alt+Tab
                IntPtr handle = new WindowInteropHelper(this).Handle;
                SetWindowLong(handle, -20, GetWindowLong(handle, -20) | 0x80);
            };
            SizeChanged += delegate { Fit(); };
            store.Changed += delegate { Apply(); };
        }

        // Shows or hides the widget as the setting says, and draws the newest values
        public void Apply()
        {
            if (!store.Settings.WidgetVisible)
            {
                if (IsVisible) Hide();
                return;
            }
            Rebuild();
            if (!IsVisible) Show();
        }

        void Rebuild()
        {
            Border plate = WidgetView.Plate(store, Theme.Hud());
            plate.Margin = new Thickness(Shadow);
            DropShadowEffect shadow = new DropShadowEffect();
            shadow.BlurRadius = 12;
            shadow.ShadowDepth = 4;
            shadow.Direction = 270;
            shadow.Opacity = 0.4;
            plate.Effect = shadow;
            root.Children.Clear();
            root.Children.Add(plate);
            root.Children.Add(close);
        }

        ContextMenu Menu()
        {
            ContextMenu menu = new ContextMenu();
            MenuItem refresh = new MenuItem();
            refresh.Header = "Refresh";
            refresh.Click += delegate { store.Refresh(true); };
            menu.Items.Add(refresh);
            Snapshot snap = store.Snapshot;
            if (snap != null && snap.Tools.Count > 1)
            {
                List<string> shown = snap.WidgetList(store.Settings.WidgetTools);
                menu.Items.Add(new Separator());
                foreach (string tool in snap.Tools)
                {
                    string name = tool;
                    bool on = shown.Contains(tool);
                    MenuItem item = new MenuItem();
                    item.Header = "Show " + ToolInfo.Name(tool);
                    item.IsChecked = on;
                    // The last tool cannot be turned off, so the widget is never empty
                    item.IsEnabled = !(shown.Count == 1 && on);
                    item.Click += delegate { store.SetWidget(name, !on); };
                    menu.Items.Add(item);
                }
                menu.Items.Add(new Separator());
            }
            MenuItem hide = new MenuItem();
            hide.Header = "Hide widget";
            hide.Click += delegate { store.WidgetVisible = false; };
            menu.Items.Add(hide);
            return menu;
        }

        // Until it is dragged, the widget keeps to the bottom right corner of the main screen, above the taskbar, whatever size
        // it grows to. The top right corner, where the macOS widget starts, is where a maximized window has its buttons.
        // Once dragged, it opens where it was left and its top left corner stays in place as the size follows the content.
        // If the widget grows past the edge of the screens, it is pushed back inside
        void Fit()
        {
            if (ActualWidth <= 0 || ActualHeight <= 0) return;
            if (store.Settings.WidgetLeft == null || store.Settings.WidgetTop == null)
            {
                Rect area = SystemParameters.WorkArea;
                Left = area.Right - ActualWidth + Shadow - 12;
                Top = area.Bottom - ActualHeight + Shadow - 12;
            }
            else if (!placed)
            {
                Left = store.Settings.WidgetLeft.Value;
                Top = store.Settings.WidgetTop.Value;
            }
            placed = true;
            double minLeft = SystemParameters.VirtualScreenLeft - Shadow;
            double minTop = SystemParameters.VirtualScreenTop - Shadow;
            double maxLeft = SystemParameters.VirtualScreenLeft + SystemParameters.VirtualScreenWidth - ActualWidth + Shadow;
            double maxTop = SystemParameters.VirtualScreenTop + SystemParameters.VirtualScreenHeight - ActualHeight + Shadow;
            Left = Math.Min(Math.Max(Left, minLeft), Math.Max(minLeft, maxLeft));
            Top = Math.Min(Math.Max(Top, minTop), Math.Max(minTop, maxTop));
        }
    }
}
