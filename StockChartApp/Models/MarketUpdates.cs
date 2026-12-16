namespace StockChartApp.Models;

public sealed record Bar(
    DateTimeOffset Time,
    decimal Open,
    decimal High,
    decimal Low,
    decimal Close,
    decimal Volume);

public sealed record TradeUpdate(
    string Symbol,
    decimal Price,
    decimal Size,
    DateTimeOffset Time);

public sealed record StockInfo(
    string Symbol,
    string Name);
