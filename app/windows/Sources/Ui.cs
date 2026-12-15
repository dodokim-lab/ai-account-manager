using System;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

// Colors and the small pieces the tray window and the widget share: text, rows, gauges, tags, buttons, and the logos.
namespace Acm
{
    sealed class Theme
    {
        public bool Dark;
        public Brush Window;
        public Brush Edge;
        public Brush Text;
        public Brush Secondary;
        // Fill of an account card and of a label tag
        public Brush Card;
        // The unfilled part of a gauge
        public Brush Track;
        public Brush Hover;
        public Brush Green;
        public Brush Orange;
        public Brush Red;

        public static readonly Color GaugeGreen = Color.FromRgb(0x34, 0xC7, 0x59);
        public static readonly Color GaugeOrange = Color.FromRgb(0xFF, 0x95, 0x00);
        public static readonly Color GaugeRed = Color.FromRgb(0xFF, 0x3B, 0x30);

        static Brush Solid(byte a, byte r, byte g, byte b)
        {
            SolidColorBrush brush = new SolidColorBrush(Color.FromArgb(a, r, g, b));
            brush.Freeze();
            return brush;
        }

        public static Brush Solid(Color color, double opacity)
        {
            return Solid((byte)Math.Round(255 * opacity), color.R, color.G, color.B);
        }

        public static Theme Light()
        {
            Theme t = new Theme();
            t.Window = Solid(0xFF, 0xF7, 0xF7, 0xF7);
            t.Edge = Solid(0x33, 0x00, 0x00, 0x00);
            t.Text = Solid(0xFF, 0x1B, 0x1B, 0x1B);
            t.Secondary = Solid(0xFF, 0x69, 0x69, 0x69);
            t.Card = Solid(0x0D, 0x00, 0x00, 0x00);
            t.Track = Solid(0x1F, 0x00, 0x00, 0x00);
            t.Hover = Solid(0x14, 0x00, 0x00, 0x00);
            // The gauge colors are too pale for text on a light window
            t.Green = Solid(0xFF, 0x1F, 0x9D, 0x45);
            t.Orange = Solid(0xFF, 0xD0, 0x72, 0x00);
            t.Red = Solid(0xFF, 0xDE, 0x30, 0x25);
            return t;
        }

        public static Theme MakeDark()
        {
            Theme t = new Theme();
            t.Dark = true;
            t.Window = Solid(0xFF, 0x2B, 0x2B, 0x2B);
            t.Edge = Solid(0x33, 0xFF, 0xFF, 0xFF);
            t.Text = Solid(0xFF, 0xFF, 0xFF, 0xFF);
            t.Secondary = Solid(0xA6, 0xFF, 0xFF, 0xFF);
            t.Card = Solid(0x12, 0xFF, 0xFF, 0xFF);
            t.Track = Solid(0x26, 0xFF, 0xFF, 0xFF);
            t.Hover = Solid(0x1F, 0xFF, 0xFF, 0xFF);
            t.Green = Solid(GaugeGreen, 1);
            t.Orange = Solid(GaugeOrange, 1);
            t.Red = Solid(GaugeRed, 1);
            return t;
        }

        // The widget is a dark plate whatever the Windows theme is, like a heads-up display
        public static Theme Hud()
        {
            Theme t = MakeDark();
            t.Window = Solid(0xE6, 0x20, 0x20, 0x20);
            t.Edge = Solid(0x2E, 0xFF, 0xFF, 0xFF);
            return t;
        }

        // Follows the app theme chosen in Windows settings. Light when the setting cannot be read
        public static Theme FromSystem()
        {
            try
            {
                object v = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1);
                if (v is int && (int)v == 0) return MakeDark();
            }
            catch (Exception)
            {
            }
            return Light();
        }

        // Text color for a usage number
        public Brush Level(double pct)
        {
            return pct >= 90 ? Red : pct >= 70 ? Orange : Green;
        }

        public static Color GaugeColor(double pct)
        {
            return pct >= 90 ? GaugeRed : pct >= 70 ? GaugeOrange : GaugeGreen;
        }

        // Border color of a tool group. Claude uses the same orange as the acm logo
        public static Color ToolColor(string tool)
        {
            switch (tool)
            {
                case "codex": return Color.FromRgb(74, 135, 245);
                case "antigravity": return Color.FromRgb(102, 158, 92);
                default: return Color.FromRgb(0xD9, 0x77, 0x57);
            }
        }
    }

    static class Ui
    {
        public static readonly FontFamily Mono = new FontFamily("Consolas");
        public static readonly FontFamily Icons = new FontFamily("Segoe MDL2 Assets");

        public static TextBlock Text(string text, double size, Brush brush)
        {
            TextBlock t = new TextBlock();
            t.Text = text;
            t.FontSize = size;
            t.Foreground = brush;
            t.VerticalAlignment = VerticalAlignment.Center;
            return t;
        }

        public static TextBlock Bold(string text, double size, Brush brush)
        {
            TextBlock t = Text(text, size, brush);
            t.FontWeight = FontWeights.SemiBold;
            return t;
        }

        public static T Tip<T>(T element, string text) where T : FrameworkElement
        {
            if (!string.IsNullOrEmpty(text)) element.ToolTip = text;
            return element;
        }

        // Children side by side with the same gap between them
        public static StackPanel Row(double gap, params UIElement[] children)
        {
            StackPanel panel = new StackPanel();
            panel.Orientation = Orientation.Horizontal;
            Fill(panel, gap, children);
            return panel;
        }

        // Children one under another with the same gap between them
        public static StackPanel Column(double gap, params UIElement[] children)
        {
            StackPanel panel = new StackPanel();
            Fill(panel, gap, children);
            return panel;
        }

        static void Fill(StackPanel panel, double gap, UIElement[] children)
        {
            foreach (UIElement child in children)
            {
                if (child == null) continue;
                Add(panel, gap, child);
            }
        }

        public static void Add(StackPanel panel, double gap, UIElement child)
        {
            FrameworkElement element = child as FrameworkElement;
            if (element != null && panel.Children.Count > 0)
            {
                Thickness m = element.Margin;
                element.Margin = panel.Orientation == Orientation.Horizontal
                    ? new Thickness(m.Left + gap, m.Top, m.Right, m.Bottom) : new Thickness(m.Left, m.Top + gap, m.Right, m.Bottom);
            }
            panel.Children.Add(child);
        }

        // left takes the room that right leaves
        public static DockPanel Split(UIElement left, UIElement right)
        {
            DockPanel panel = new DockPanel();
            if (right != null)
            {
                DockPanel.SetDock(right, Dock.Right);
                panel.Children.Add(right);
            }
            panel.Children.Add(left);
            return panel;
        }

        // A cell of a fixed width, so columns line up across rows
        public static Border Cell(double width, HorizontalAlignment align, FrameworkElement child)
        {
            Border cell = new Border();
            cell.Width = width;
            if (child != null)
            {
                child.HorizontalAlignment = align;
                cell.Child = child;
            }
            return cell;
        }

        public static Border Box(Brush fill, Brush edge, double radius, Thickness padding, UIElement child)
        {
            Border box = new Border();
            box.Background = fill;
            if (edge != null)
            {
                box.BorderBrush = edge;
                box.BorderThickness = new Thickness(1);
            }
            box.CornerRadius = new CornerRadius(radius);
            box.Padding = padding;
            box.Child = child;
            return box;
        }

        // A gauge that fills up to the usage
        public static FrameworkElement Gauge(double pct, double height, Brush track)
        {
            double used = Math.Min(Math.Max(double.IsNaN(pct) ? 0 : pct, 0), 100);
            Grid grid = new Grid();
            grid.Height = height;
            grid.VerticalAlignment = VerticalAlignment.Center;
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(used, GridUnitType.Star) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(100 - used, GridUnitType.Star) });
            Border back = new Border();
            back.Background = track;
            back.CornerRadius = new CornerRadius(height / 2);
            Grid.SetColumnSpan(back, 2);
            grid.Children.Add(back);
            if (used > 0)
            {
                Color color = Theme.GaugeColor(pct);
                Border fill = new Border();
                LinearGradientBrush brush = new LinearGradientBrush(Color.FromArgb(0xFF, Lift(color.R), Lift(color.G), Lift(color.B)), color, 90);
                brush.Freeze();
                fill.Background = brush;
                fill.CornerRadius = new CornerRadius(height / 2);
                fill.MinWidth = height;
                grid.Children.Add(fill);
            }
            return grid;
        }

        static byte Lift(byte channel)
        {
            return (byte)Math.Min(255, channel + 28);
        }

        // A small rounded label, such as the plan name
        public static Border Tag(string text, double size, Brush foreground, Brush fill, Brush edge)
        {
            TextBlock label = Text(text, size, foreground);
            label.FontWeight = FontWeights.Medium;
            Border tag = new Border();
            tag.Background = fill;
            if (edge != null)
            {
                tag.BorderBrush = edge;
                tag.BorderThickness = new Thickness(0.75);
            }
            tag.CornerRadius = new CornerRadius(size * 0.7);
            tag.Padding = new Thickness(5, 0, 5, 1);
            tag.VerticalAlignment = VerticalAlignment.Center;
            tag.Child = label;
            return tag;
        }

        // Primary account tag. Turns orange when the account passed the reserve threshold and was left out of automatic picks
        public static Border ReserveTag(Theme theme, bool held, bool compact)
        {
            string text = compact ? "Primary" : held ? "Primary · not picked" : "Primary account";
            Border tag = Tag(text, compact ? 9.5 : 10.5, held ? Brushes.White : theme.Secondary,
                             held ? Theme.Solid(Theme.GaugeOrange, 1) : theme.Track, null);
            ((TextBlock)tag.Child).FontWeight = FontWeights.SemiBold;
            return Tip(tag, held ? "Left out of automatic picks for new sessions to keep headroom for publishing artifacts"
                                 : "This primary account collects and publishes artifacts, so other accounts are picked first");
        }

        // A flat button drawn by the app, so it fits the light and the dark window alike
        public static Border Button(Theme theme, UIElement content, Action click, bool framed)
        {
            Border button = new Border();
            button.Background = Brushes.Transparent;
            button.CornerRadius = new CornerRadius(4);
            button.Padding = framed ? new Thickness(9, 3, 9, 4) : new Thickness(5, 3, 5, 3);
            if (framed)
            {
                button.BorderBrush = theme.Edge;
                button.BorderThickness = new Thickness(1);
            }
            button.Child = content;
            button.VerticalAlignment = VerticalAlignment.Center;
            button.Cursor = Cursors.Hand;
            button.MouseEnter += delegate { button.Background = theme.Hover; };
            button.MouseLeave += delegate { button.Background = Brushes.Transparent; };
            button.MouseLeftButtonUp += delegate(object sender, MouseButtonEventArgs e)
            {
                e.Handled = true;
                if (click != null) click();
            };
            return button;
        }

        public static Border TextButton(Theme theme, string text, Action click)
        {
            return Button(theme, Text(text, 12, theme.Text), click, true);
        }

        public static CheckBox Check(Theme theme, string text, bool on, bool enabled, Action<bool> changed)
        {
            CheckBox box = new CheckBox();
            box.Content = text;
            box.FontSize = 11.5;
            box.Foreground = theme.Text;
            box.IsChecked = on;
            box.IsEnabled = enabled;
            box.VerticalAlignment = VerticalAlignment.Center;
            box.VerticalContentAlignment = VerticalAlignment.Center;
            // Set after IsChecked, so building the window does not count as a click
            box.Click += delegate { changed(box.IsChecked == true); };
            return box;
        }

        // Tool logo. Trademarked images are not kept in the repo, so each tool gets a symbol on its color
        public static FrameworkElement ToolLogo(string tool, double size)
        {
            FrameworkElement mark;
            if (tool == "codex" || tool == "antigravity")
            {
                TextBlock letters = new TextBlock();
                letters.Text = tool == "codex" ? ">_" : "A";
                letters.FontFamily = Mono;
                letters.FontWeight = FontWeights.Bold;
                letters.FontSize = size * 0.52;
                letters.Foreground = Brushes.White;
                mark = letters;
            }
            else
            {
                // A six-pointed star drawn as three strokes. A font glyph for it looks different on every machine
                GeometryGroup rays = new GeometryGroup();
                double middle = size / 2, reach = size * 0.27;
                foreach (double degrees in new double[] { 90, 30, 150 })
                {
                    double dx = Math.Cos(degrees * Math.PI / 180) * reach, dy = Math.Sin(degrees * Math.PI / 180) * reach;
                    rays.Children.Add(new LineGeometry(new Point(middle - dx, middle - dy), new Point(middle + dx, middle + dy)));
                }
                System.Windows.Shapes.Path star = new System.Windows.Shapes.Path();
                star.Data = rays;
                star.Stroke = Brushes.White;
                star.StrokeThickness = size * 0.1;
                star.StrokeStartLineCap = PenLineCap.Round;
                star.StrokeEndLineCap = PenLineCap.Round;
                star.Width = size;
                star.Height = size;
                mark = star;
            }
            mark.HorizontalAlignment = HorizontalAlignment.Center;
            mark.VerticalAlignment = VerticalAlignment.Center;
            Border logo = new Border();
            logo.Width = size;
            logo.Height = size;
            logo.CornerRadius = new CornerRadius(size * 0.24);
            logo.Background = tool == "codex" ? Brushes.Black : Theme.Solid(Theme.ToolColor(tool), 1);
            logo.Child = mark;
            logo.VerticalAlignment = VerticalAlignment.Center;
            return logo;
        }
    }

    // acm logo. Same drawing as docs/logo.svg: the next-pick mark and two usage bars
    static class Logo
    {
        public static Drawing Art()
        {
            DrawingGroup group = new DrawingGroup();
            using (DrawingContext dc = group.Open())
            {
                dc.PushClip(new RectangleGeometry(new Rect(0, 0, 512, 512), 112, 112));
                dc.DrawRectangle(Theme.Solid(Theme.ToolColor("claude"), 1), null, new Rect(0, 0, 512, 512));
                StreamGeometry mark = new StreamGeometry();
                using (StreamGeometryContext path = mark.Open())
                {
                    path.BeginFigure(new Point(72, 148), true, true);
                    path.LineTo(new Point(144, 196), true, false);
                    path.LineTo(new Point(72, 244), true, false);
                }
                mark.Freeze();
                dc.DrawGeometry(Theme.Solid(Color.FromRgb(0x1F, 0x1E, 0x1D), 1), null, mark);
                Color cream = Color.FromRgb(0xF5, 0xF0, 0xE8);
                double[][] bars = { new double[] { 160, 184 }, new double[] { 280, 104 } };
                foreach (double[] bar in bars)
                {
                    dc.DrawRoundedRectangle(Theme.Solid(cream, 0.4), null, new Rect(172, bar[0], 268, 72), 36, 36);
                    dc.DrawRoundedRectangle(Theme.Solid(cream, 1), null, new Rect(172, bar[0], bar[1], 72), 36, 36);
                }
                dc.Pop();
            }
            group.Freeze();
            return group;
        }

        public static FrameworkElement Element(double size)
        {
            Image image = new Image();
            image.Source = new DrawingImage(Art());
            image.Width = size;
            image.Height = size;
            image.VerticalAlignment = VerticalAlignment.Center;
            return image;
        }

        // The logo as pixels, four bytes each in blue, green, red, alpha order, top row first
        public static byte[] Pixels(int size)
        {
            DrawingVisual visual = new DrawingVisual();
            using (DrawingContext dc = visual.RenderOpen())
            {
                dc.PushTransform(new ScaleTransform(size / 512.0, size / 512.0));
                dc.DrawDrawing(Art());
                dc.Pop();
            }
            RenderTargetBitmap bitmap = new RenderTargetBitmap(size, size, 96, 96, PixelFormats.Pbgra32);
            bitmap.Render(visual);
            // Icons keep color and alpha apart, and the render multiplies them
            FormatConvertedBitmap straight = new FormatConvertedBitmap(bitmap, PixelFormats.Bgra32, null, 0);
            byte[] pixels = new byte[size * size * 4];
            straight.CopyPixels(pixels, size * 4, 0);
            return pixels;
        }

        // An .ico file with the logo in the sizes Windows asks for. Each picture is a 32-bit bitmap, which every icon reader takes
        public static byte[] IcoFile()
        {
            int[] sizes = { 16, 20, 24, 32, 40, 48, 64, 256 };
            List<byte[]> images = new List<byte[]>();
            foreach (int size in sizes) images.Add(IcoImage(size));
            using (MemoryStream stream = new MemoryStream())
            using (BinaryWriter w = new BinaryWriter(stream))
            {
                w.Write((short)0);
                w.Write((short)1);
                w.Write((short)sizes.Length);
                int offset = 6 + 16 * sizes.Length;
                for (int i = 0; i < sizes.Length; i++)
                {
                    // 0 stands for 256 in the one-byte size fields
                    w.Write((byte)(sizes[i] == 256 ? 0 : sizes[i]));
                    w.Write((byte)(sizes[i] == 256 ? 0 : sizes[i]));
                    w.Write((byte)0);
                    w.Write((byte)0);
                    w.Write((short)1);
                    w.Write((short)32);
                    w.Write(images[i].Length);
                    w.Write(offset);
                    offset += images[i].Length;
                }
                foreach (byte[] image in images) w.Write(image);
                w.Flush();
                return stream.ToArray();
            }
        }

        static byte[] IcoImage(int size)
        {
            byte[] pixels = Pixels(size);
            // One bit per pixel, rows padded to four bytes. All zero, since the alpha channel already says what shows
            int maskRow = ((size + 31) / 32) * 4;
            using (MemoryStream stream = new MemoryStream())
            using (BinaryWriter w = new BinaryWriter(stream))
            {
                w.Write(40);
                w.Write(size);
                // The height counts the color rows and the mask rows
                w.Write(size * 2);
                w.Write((short)1);
                w.Write((short)32);
                w.Write(0);
                w.Write(size * size * 4 + maskRow * size);
                w.Write(0);
                w.Write(0);
                w.Write(0);
                w.Write(0);
                // Bitmap rows run from the bottom up
                for (int y = size - 1; y >= 0; y--) w.Write(pixels, y * size * 4, size * 4);
                w.Write(new byte[maskRow * size]);
                w.Flush();
                return stream.ToArray();
            }
        }
    }
}
