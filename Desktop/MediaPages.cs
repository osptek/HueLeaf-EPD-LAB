using System;
using System.IO;
using System.Linq;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

namespace HueLeaf.Desktop;

public partial class MainWindow
{
    const string MediaMuted = "#596871", MediaGreen = "#00725F";
    static readonly string[] MediaLevels = { "0", "K", "S", "SK", "W", "WK", "SW", "SWK" };
    static readonly string[] MediaTints = { "#188B74", "#4F79BE", "#DEA637", "#E9EFED", "#AC78BD", "#D96D53", "#2A98B3", "#697C5C" };
    static readonly string[] MediaImageCodes = { "K", "R", "Y", "B", "G" };
    static readonly string[] MediaColors = { "黑", "红", "黄", "蓝", "绿" };
    static readonly string[] MediaInks = { "#24323A", "#CD4146", "#D89B19", "#3775B8", "#338C68" };

    static int MInt(TextBox field, string label, int from, int to)
    {
        if (int.TryParse(field.Text.Trim(), out int value) && value >= from && value <= to) return value;
        field.Focus();
        field.SelectAll();
        throw new InvalidOperationException($"{label}须为 {from}–{to} 的整数");
    }

    static double MNum(TextBox field, string label, double from, double to)
    {
        if (double.TryParse(field.Text.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out double value)
            && double.IsFinite(value) && value >= from && value <= to) return value;
        field.Focus();
        field.SelectAll();
        throw new InvalidOperationException($"{label}范围 {from}–{to}");
    }

    static int Mi(JsonNode? value, int fallback = 0) => int.TryParse(value?.ToString(), out var i) ? i : fallback;
    static string Ms(JsonNode? value, string fallback = "—") => value?.ToString() ?? fallback;
    static string Mf(JsonNode? value, int digits = 2) => double.TryParse(value?.ToString(), NumberStyles.Float,
        CultureInfo.InvariantCulture, out var n) ? n.ToString("F" + digits, CultureInfo.InvariantCulture) : "—";
    static string MTriplet(JsonNode? value) => value is JsonArray rgb ? string.Join(", ", rgb.Select(v => Ms(v))) : "—";
    static string MHex(JsonNode? value) => value is JsonArray rgb && rgb.Count == 3
        ? "#" + string.Concat(rgb.Select(v => Math.Clamp(Mi(v), 0, 255).ToString("X2"))) : "#FFFFFF";
    static string MWarn(JsonNode? value) => value is JsonArray a
        ? string.Join("　", a.Select(v => Ms(v)).Distinct()) : "";

    TextBlock MSub(string caption) => Txt(caption, 12, MediaMuted);
    TextBlock MHeading(string caption) => Txt(caption, 15, null, true);
    TextBlock MMono(string label, string? ink = null, double size = 13)
    {
        var t = Txt(label, size, ink);
        t.FontFamily = new FontFamily("Cascadia Mono, Consolas, Microsoft YaHei UI");
        return t;
    }

    StackPanel MField(string caption, FrameworkElement field)
    {
        AutomationProperties.SetName(field, caption);
        var p = new StackPanel();
        var label = MSub(caption);
        label.Margin = new Thickness(0,0,0,5);
        p.Children.Add(label);
        p.Children.Add(field);
        return p;
    }

    static CheckBox MCheck(string label, bool state) => new()
    {
        Content = label, IsChecked = state, VerticalAlignment = VerticalAlignment.Center,
        MinHeight = 30, VerticalContentAlignment = VerticalAlignment.Center
    };

    static Expander MExpand(string title, UIElement item, bool expanded = false) =>
        new() { Header = title, Content = item, IsExpanded = expanded, Padding = new Thickness(0,6,0,0) };

    Button MButton(string caption, Func<Task> work, bool main = false)
    {
        bool active = false;
        Button button = null!;
        button = Btn(caption, async () =>
        {
            if (active) return;
            active = true;
            button.IsEnabled = false;
            try { await Guard(work); }
            finally { active = false; button.IsEnabled = true; }
        }, main);
        return button;
    }

    Button MClick(string caption, Action action, bool main = false) =>
        MButton(caption, () => { action(); return Task.CompletedTask; }, main);

    static Image MImage(double height)
    {
        var image = new Image { Height = height, Stretch = Stretch.Uniform, HorizontalAlignment = HorizontalAlignment.Stretch };
        RenderOptions.SetBitmapScalingMode(image, BitmapScalingMode.NearestNeighbor);
        return image;
    }

    static BitmapImage MBitmap(JsonNode? src)
    {
        string text = src?.ToString() ?? throw new InvalidDataException("图像为空");
        int p = text.IndexOf(',');
        using var bytes = new MemoryStream(Convert.FromBase64String(text[(p+1)..]));
        var bitmap = new BitmapImage();
        bitmap.BeginInit();
        bitmap.CacheOption = BitmapCacheOption.OnLoad;
        bitmap.StreamSource = bytes;
        bitmap.EndInit();
        bitmap.Freeze();
        return bitmap;
    }

    Border MChip(string color, double size = 15) => new()
    {
        Width = size, Height = size, Background = BrushOf(color),
        BorderBrush = BrushOf("#CBD4D8"), BorderThickness = new Thickness(.5),
        CornerRadius = new CornerRadius(3), VerticalAlignment = VerticalAlignment.Center
    };

    // Star widths keep controls inside the page column, even at narrow window sizes.
    Grid MLine(params (double width, UIElement element)[] parts)
    {
        var grid = new Grid();
        int i = 0;
        foreach (var (width, element) in parts)
        {
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = width > 0
                ? new GridLength(width) : new GridLength(Math.Max(1,-width), GridUnitType.Star) });
            var container = new Border { Child = element, Margin = new Thickness(0,3,i == parts.Length-1 ? 0 : 7,3),
                VerticalAlignment = VerticalAlignment.Center };
            Grid.SetColumn(container, i++);
            grid.Children.Add(container);
        }
        return grid;
    }

    Border MRow(UIElement item, bool header = false, bool selected = false) => new()
    {
        Child = item, Padding = new Thickness(7, header ? 4 : 2, 7, header ? 4 : 2),
        BorderThickness = new Thickness(0,0,0,1), BorderBrush = BrushOf("#E6ECEE"),
        Background = selected ? BrushOf("#DEF2EC") : header ? BrushOf("#F4F7F8") : Brushes.Transparent
    };

    StackPanel MInfo(params (string key,string value)[] values)
    {
        var p = new StackPanel();
        foreach (var (key,value) in values)
        {
            var data = Txt(value,13);
            data.TextWrapping = TextWrapping.Wrap;
            data.TextAlignment = TextAlignment.Right;
            p.Children.Add(MRow(MLine((91,MSub(key)),(-1,data))));
        }
        return p;
    }

    static ScrollViewer MScroll(UIElement child, double height) => new()
    {
        Content = child, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, MaxHeight = height
    };

    static readonly JsonSerializerOptions MediaPrint = new() { WriteIndented=true, Encoder=System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
    void MWriteJson(string name, JsonNode node)
    {
        var save = new SaveFileDialog { FileName=name, InitialDirectory=storage.Results, Filter="JSON 文件|*.json", AddExtension=true };
        if (save.ShowDialog(this) != true) return;
        File.WriteAllText(save.FileName,node.ToJsonString(MediaPrint));
        Note("已导出 " + Path.GetFileName(save.FileName));
    }

    static JsonNode MReadJson(string name, long cap=5000000)
    {
        if (new FileInfo(name).Length > cap) throw new InvalidDataException("文件太大");
        return JsonNode.Parse(File.ReadAllText(name)) ?? throw new InvalidDataException("文件为空");
    }

    static TextBox MCodeBox(string value, double height) => new()
    {
        Text=value, Height=height, AcceptsReturn=true, AcceptsTab=true,
        VerticalScrollBarVisibility=ScrollBarVisibility.Auto, HorizontalScrollBarVisibility=ScrollBarVisibility.Auto,
        FontFamily=new FontFamily("Cascadia Mono, Consolas, Microsoft YaHei UI"), FontSize=13,
        Padding=new Thickness(8), VerticalContentAlignment=VerticalAlignment.Top, TextWrapping=TextWrapping.NoWrap
    };
}
