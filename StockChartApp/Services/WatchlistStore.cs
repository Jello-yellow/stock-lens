using System.IO;
using System.Text.Json;
using StockChartApp.Models;

namespace StockChartApp.Services;

public static class WatchlistStore
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNameCaseInsensitive = true,
        WriteIndented = true
    };

    private static readonly string FilePath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "StockChartApp",
        "watchlist.json");

    public static List<StockInfo> Load()
    {
        try
        {
            if (!File.Exists(FilePath))
            {
                return DefaultItems();
            }

            var json = File.ReadAllText(FilePath);
            var items = JsonSerializer.Deserialize<List<StockInfo>>(json, JsonOptions);
            if (items is null)
            {
                return DefaultItems();
            }

            return items
                .Where(item => !string.IsNullOrWhiteSpace(item.Symbol))
                .Select(item =>
                {
                    var symbol = item.Symbol.Trim().ToUpperInvariant();
                    var name = string.IsNullOrWhiteSpace(item.Name) ? symbol : item.Name.Trim();
                    return new StockInfo(symbol, name);
                })
                .GroupBy(item => item.Symbol, StringComparer.OrdinalIgnoreCase)
                .Select(group => group.First())
                .ToList();
        }
        catch (Exception ex)
        {
            AppLog.Error($"Could not read watchlist: {ex.Message}");
            return DefaultItems();
        }
    }

    public static void Save(IEnumerable<StockInfo> items)
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(FilePath)!);
            var json = JsonSerializer.Serialize(items.ToList(), JsonOptions);
            File.WriteAllText(FilePath, json);
        }
        catch (Exception ex)
        {
            AppLog.Error($"Could not save watchlist: {ex.Message}");
        }
    }

    private static List<StockInfo> DefaultItems()
    {
        return new List<StockInfo>
        {
            new("AAPL", "Apple Inc."),
            new("MSFT", "Microsoft Corporation"),
            new("NVDA", "NVIDIA Corporation"),
            new("TSLA", "Tesla, Inc."),
            new("SPY", "SPDR S&P 500 ETF Trust")
        };
    }
}
