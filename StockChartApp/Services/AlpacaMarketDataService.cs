using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using StockChartApp.Models;

namespace StockChartApp.Services;

public sealed class AlpacaMarketDataService : IDisposable
{
    private const string DataBaseUrl = "https://data.alpaca.markets";
    private const string StreamBaseUrl = "wss://stream.data.alpaca.markets";

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNameCaseInsensitive = true
    };

    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(25) };
    private readonly SemaphoreSlim _lifecycleGate = new(1, 1);

    private ClientWebSocket? _socket;
    private CancellationTokenSource? _streamCts;
    private Task? _streamTask;
    private bool _disposed;

    public event Action<string>? StatusChanged;
    public event Action<TradeUpdate>? TradeReceived;
    public event Action<string, Bar>? BarReceived;
    public event Action<string>? StreamError;

    public async Task<IReadOnlyList<Bar>> GetMinuteBarsAsync(
        string symbol,
        string feed,
        string apiKey,
        string apiSecret,
        CancellationToken cancellationToken)
    {
        var start = DateTimeOffset.UtcNow
            .AddDays(-10)
            .UtcDateTime
            .ToString("yyyy-MM-ddTHH:mm:ssZ", CultureInfo.InvariantCulture);

        var url = $"{DataBaseUrl}/v2/stocks/bars" +
                  $"?symbols={Uri.EscapeDataString(symbol)}" +
                  "&timeframe=1Min" +
                  $"&start={Uri.EscapeDataString(start)}" +
                  "&limit=1000" +
                  "&adjustment=raw" +
                  $"&feed={Uri.EscapeDataString(feed)}" +
                  "&sort=desc";

        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        request.Headers.TryAddWithoutValidation("APCA-API-KEY-ID", apiKey);
        request.Headers.TryAddWithoutValidation("APCA-API-SECRET-KEY", apiSecret);
        request.Headers.TryAddWithoutValidation("Accept", "application/json");

        using var response = await _http
            .SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken)
            .ConfigureAwait(false);
        var body = await response.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);

        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException(BuildApiError(response.StatusCode, body));
        }

        BarsResponse? parsed;
        try
        {
            parsed = JsonSerializer.Deserialize<BarsResponse>(body, JsonOptions);
        }
        catch (JsonException ex)
        {
            throw new InvalidOperationException("Alpaca returned an unexpected history response.", ex);
        }

        if (parsed?.Bars is null || parsed.Bars.Count == 0)
        {
            return Array.Empty<Bar>();
        }

        if (!parsed.Bars.TryGetValue(symbol, out var rawBars))
        {
            rawBars = parsed.Bars.Values.FirstOrDefault() ?? new List<AlpacaBar>();
        }

        return rawBars
            .Select(bar => bar.ToBar())
            .Where(bar => bar is not null)
            .Select(bar => bar!)
            .OrderBy(bar => bar.Time)
            .ToList();
    }

    public async Task<IReadOnlyList<StockInfo>> GetUsEquityAssetsAsync(
        string apiKey,
        string apiSecret,
        CancellationToken cancellationToken)
    {
        var baseUrls = new[]
        {
            "https://paper-api.alpaca.markets",
            "https://api.alpaca.markets"
        };
        var errors = new List<string>();

        foreach (var baseUrl in baseUrls)
        {
            var url = $"{baseUrl}/v2/assets?status=active&asset_class=us_equity";

            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            request.Headers.TryAddWithoutValidation("APCA-API-KEY-ID", apiKey);
            request.Headers.TryAddWithoutValidation("APCA-API-SECRET-KEY", apiSecret);
            request.Headers.TryAddWithoutValidation("Accept", "application/json");

            using var response = await _http
                .SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken)
                .ConfigureAwait(false);
            var body = await response.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);

            if (!response.IsSuccessStatusCode)
            {
                errors.Add(BuildApiError(response.StatusCode, body));
                continue;
            }

            List<AlpacaAsset>? assets;
            try
            {
                assets = JsonSerializer.Deserialize<List<AlpacaAsset>>(body, JsonOptions);
            }
            catch (JsonException ex)
            {
                throw new InvalidOperationException("Alpaca returned an unexpected assets response.", ex);
            }

            if (assets is null)
            {
                return Array.Empty<StockInfo>();
            }

            return assets
                .Where(asset => asset.Tradable && !string.IsNullOrWhiteSpace(asset.Symbol))
                .Select(asset =>
                {
                    var symbol = asset.Symbol!.Trim().ToUpperInvariant();
                    var name = string.IsNullOrWhiteSpace(asset.Name) ? symbol : asset.Name.Trim();
                    return new StockInfo(symbol, name);
                })
                .GroupBy(asset => asset.Symbol, StringComparer.OrdinalIgnoreCase)
                .Select(group => group.First())
                .OrderBy(asset => asset.Symbol, StringComparer.OrdinalIgnoreCase)
                .ToList();
        }

        throw new InvalidOperationException(errors.Count > 0
            ? string.Join(" ", errors)
            : "Could not load the Alpaca stock list.");
    }

    public async Task StartStreamingAsync(
        string symbol,
        string feed,
        string apiKey,
        string apiSecret)
    {
        await _lifecycleGate.WaitAsync().ConfigureAwait(false);
        try
        {
            await StopStreamingCoreAsync().ConfigureAwait(false);

            if (_disposed)
            {
                return;
            }

            _streamCts = new CancellationTokenSource();
            var token = _streamCts.Token;
            _streamTask = Task.Run(
                () => StreamLoopAsync(symbol, feed, apiKey, apiSecret, token),
                token);
        }
        finally
        {
            _lifecycleGate.Release();
        }
    }

    public async Task StopStreamingAsync()
    {
        await _lifecycleGate.WaitAsync().ConfigureAwait(false);
        try
        {
            await StopStreamingCoreAsync().ConfigureAwait(false);
        }
        finally
        {
            _lifecycleGate.Release();
        }
    }

    private async Task StopStreamingCoreAsync()
    {
        var cts = _streamCts;
        var task = _streamTask;
        var socket = _socket;

        _streamCts = null;
        _streamTask = null;
        _socket = null;

        if (cts is not null)
        {
            try
            {
                cts.Cancel();
            }
            catch
            {
                // Ignore cancellation failures during shutdown.
            }
        }

        if (socket is not null)
        {
            try
            {
                socket.Abort();
            }
            catch
            {
                // Ignore socket abort failures during shutdown.
            }
        }

        if (task is not null)
        {
            try
            {
                await task.ConfigureAwait(false);
            }
            catch
            {
                // The stream task handles its own errors.
            }
        }

        cts?.Dispose();
    }

    private async Task StreamLoopAsync(
        string symbol,
        string feed,
        string apiKey,
        string apiSecret,
        CancellationToken cancellationToken)
    {
        var url = new Uri($"{StreamBaseUrl}/v2/{feed}");

        while (!cancellationToken.IsCancellationRequested)
        {
            ClientWebSocket? socket = null;

            try
            {
                socket = new ClientWebSocket();
                socket.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
                _socket = socket;

                StatusChanged?.Invoke("Connecting to Alpaca...");
                await socket.ConnectAsync(url, cancellationToken).ConfigureAwait(false);

                var buffer = new byte[64 * 1024];
                var authSent = false;
                var subscribed = false;

                while (socket.State == WebSocketState.Open && !cancellationToken.IsCancellationRequested)
                {
                    var json = await ReceiveTextAsync(socket, buffer, cancellationToken).ConfigureAwait(false);
                    if (json is null)
                    {
                        break;
                    }

                    using var document = JsonDocument.Parse(json);
                    if (document.RootElement.ValueKind != JsonValueKind.Array)
                    {
                        continue;
                    }

                    foreach (var message in document.RootElement.EnumerateArray())
                    {
                        if (message.ValueKind != JsonValueKind.Object)
                        {
                            continue;
                        }

                        var type = GetString(message, "T");

                        if (type == "success")
                        {
                            var text = GetString(message, "msg");

                            if (text == "connected" && !authSent)
                            {
                                authSent = true;
                                await SendJsonAsync(
                                    socket,
                                    new { action = "auth", key = apiKey, secret = apiSecret },
                                    cancellationToken).ConfigureAwait(false);
                                StatusChanged?.Invoke("Authenticating...");
                            }
                            else if (text == "authenticated" && !subscribed)
                            {
                                subscribed = true;
                                await SendJsonAsync(
                                    socket,
                                    new
                                    {
                                        action = "subscribe",
                                        trades = new[] { symbol },
                                        bars = new[] { symbol },
                                        updatedBars = new[] { symbol }
                                    },
                                    cancellationToken).ConfigureAwait(false);
                                StatusChanged?.Invoke($"Authenticated. Subscribing to {symbol}...");
                            }

                            continue;
                        }

                        switch (type)
                        {
                            case "subscription":
                                StatusChanged?.Invoke($"Live: {symbol} on the {feed.ToUpperInvariant()} feed");
                                break;

                            case "t":
                                if (TryParseTrade(message, out var trade))
                                {
                                    TradeReceived?.Invoke(trade);
                                }

                                break;

                            case "b":
                            case "u":
                                if (TryParseBar(message, out var barSymbol, out var bar))
                                {
                                    BarReceived?.Invoke(barSymbol, bar);
                                }

                                break;

                            case "error":
                                var code = message.TryGetProperty("code", out var codeElement) &&
                                           codeElement.TryGetInt32(out var parsedCode)
                                    ? parsedCode
                                    : 0;
                                var errorText = GetString(message, "msg") ?? "Unknown stream error";
                                throw new AlpacaStreamException($"Alpaca stream error {code}: {errorText}");
                        }
                    }
                }

                if (!cancellationToken.IsCancellationRequested)
                {
                    StatusChanged?.Invoke("Stream closed. Reconnecting in 3 seconds...");
                }
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                break;
            }
            catch (AlpacaStreamException ex)
            {
                StreamError?.Invoke(ex.Message);
                break;
            }
            catch (Exception ex) when (!cancellationToken.IsCancellationRequested)
            {
                StatusChanged?.Invoke($"Stream disconnected: {SimplifyException(ex)} Reconnecting in 3 seconds...");
            }
            finally
            {
                if (ReferenceEquals(_socket, socket))
                {
                    _socket = null;
                }

                socket?.Dispose();
            }

            if (cancellationToken.IsCancellationRequested)
            {
                break;
            }

            try
            {
                await Task.Delay(TimeSpan.FromSeconds(3), cancellationToken).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                break;
            }
        }
    }

    private static async Task<string?> ReceiveTextAsync(
        ClientWebSocket socket,
        byte[] buffer,
        CancellationToken cancellationToken)
    {
        using var stream = new MemoryStream();

        while (true)
        {
            var result = await socket
                .ReceiveAsync(new ArraySegment<byte>(buffer), cancellationToken)
                .ConfigureAwait(false);

            if (result.MessageType == WebSocketMessageType.Close)
            {
                return null;
            }

            if (result.Count > 0)
            {
                stream.Write(buffer, 0, result.Count);
            }

            if (result.EndOfMessage)
            {
                return Encoding.UTF8.GetString(stream.GetBuffer(), 0, (int)stream.Length);
            }
        }
    }

    private static async Task SendJsonAsync(
        ClientWebSocket socket,
        object payload,
        CancellationToken cancellationToken)
    {
        var bytes = JsonSerializer.SerializeToUtf8Bytes(payload);
        await socket
            .SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text, true, cancellationToken)
            .ConfigureAwait(false);
    }

    private static bool TryParseTrade(JsonElement message, out TradeUpdate trade)
    {
        trade = default!;

        if (!TryGetString(message, "S", out var symbol) || string.IsNullOrWhiteSpace(symbol))
        {
            return false;
        }

        if (!TryGetDecimal(message, "p", out var price))
        {
            return false;
        }

        _ = TryGetDecimal(message, "s", out var size);

        if (!TryGetTimestamp(message, "t", out var time))
        {
            return false;
        }

        trade = new TradeUpdate(symbol, price, size, time);
        return true;
    }

    private static bool TryParseBar(JsonElement message, out string symbol, out Bar bar)
    {
        symbol = string.Empty;
        bar = default!;

        if (!TryGetString(message, "S", out symbol) || string.IsNullOrWhiteSpace(symbol))
        {
            return false;
        }

        if (!TryGetDecimal(message, "o", out var open) ||
            !TryGetDecimal(message, "h", out var high) ||
            !TryGetDecimal(message, "l", out var low) ||
            !TryGetDecimal(message, "c", out var close) ||
            !TryGetTimestamp(message, "t", out var time))
        {
            return false;
        }

        _ = TryGetDecimal(message, "v", out var volume);
        bar = new Bar(time, open, high, low, close, volume);
        return true;
    }

    private static bool TryGetDecimal(JsonElement element, string name, out decimal value)
    {
        value = 0m;
        return element.TryGetProperty(name, out var property) &&
               property.ValueKind == JsonValueKind.Number &&
               property.TryGetDecimal(out value);
    }

    private static bool TryGetTimestamp(JsonElement element, string name, out DateTimeOffset time)
    {
        time = default;
        var raw = GetString(element, name);

        if (string.IsNullOrWhiteSpace(raw))
        {
            return false;
        }

        if (DateTimeOffset.TryParse(
                raw,
                CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,
                out time))
        {
            return true;
        }

        // Alpaca trade timestamps can have nanosecond precision. .NET parses up to 7 fractional digits.
        var dot = raw.IndexOf('.');
        if (dot < 0)
        {
            return false;
        }

        var end = dot + 1;
        while (end < raw.Length && char.IsDigit(raw[end]))
        {
            end++;
        }

        if (end - dot - 1 <= 7)
        {
            return false;
        }

        var trimmed = raw[..(dot + 8)] + raw[end..];
        return DateTimeOffset.TryParse(
            trimmed,
            CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,
            out time);
    }

    private static bool TryGetString(JsonElement element, string name, out string value)
    {
        value = string.Empty;
        if (!element.TryGetProperty(name, out var property) ||
            property.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        value = property.GetString() ?? string.Empty;
        return true;
    }

    private static string? GetString(JsonElement element, string name)
    {
        return element.TryGetProperty(name, out var property) &&
               property.ValueKind == JsonValueKind.String
            ? property.GetString()
            : null;
    }

    private static string BuildApiError(HttpStatusCode statusCode, string body)
    {
        var detail = body.Trim();

        try
        {
            using var document = JsonDocument.Parse(body);
            var message = GetString(document.RootElement, "message");
            if (!string.IsNullOrWhiteSpace(message))
            {
                detail = message;
            }
        }
        catch
        {
            // Keep the raw response body when it is not JSON.
        }

        if (detail.Length > 300)
        {
            detail = detail[..300] + "...";
        }

        return $"Alpaca request failed ({(int)statusCode} {statusCode}): {detail}";
    }

    private static string SimplifyException(Exception exception)
    {
        var message = exception.Message;

        if (exception.InnerException is not null &&
            !string.IsNullOrWhiteSpace(exception.InnerException.Message))
        {
            message += " " + exception.InnerException.Message;
        }

        if (message.Length > 180)
        {
            message = message[..180] + "...";
        }

        return message;
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;

        try
        {
            StopStreamingAsync().GetAwaiter().GetResult();
        }
        catch
        {
            // Ignore shutdown failures.
        }

        _http.Dispose();
        _lifecycleGate.Dispose();
    }

    private sealed class AlpacaStreamException : Exception
    {
        public AlpacaStreamException(string message) : base(message)
        {
        }
    }
}

internal sealed class BarsResponse
{
    [JsonPropertyName("bars")]
    public Dictionary<string, List<AlpacaBar>>? Bars { get; set; }
}

internal sealed class AlpacaAsset
{
    [JsonPropertyName("symbol")]
    public string? Symbol { get; set; }

    [JsonPropertyName("name")]
    public string? Name { get; set; }

    [JsonPropertyName("tradable")]
    public bool Tradable { get; set; }
}

internal sealed class AlpacaBar
{
    [JsonPropertyName("t")]
    public string? T { get; set; }

    [JsonPropertyName("o")]
    public decimal O { get; set; }

    [JsonPropertyName("h")]
    public decimal H { get; set; }

    [JsonPropertyName("l")]
    public decimal L { get; set; }

    [JsonPropertyName("c")]
    public decimal C { get; set; }

    [JsonPropertyName("v")]
    public decimal V { get; set; }

    public Bar? ToBar()
    {
        if (string.IsNullOrWhiteSpace(T) ||
            !DateTimeOffset.TryParse(
                T,
                CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,
                out var time))
        {
            return null;
        }

        if (O <= 0m || H <= 0m || L <= 0m || C <= 0m)
        {
            return null;
        }

        return new Bar(time, O, H, L, C, V);
    }
}
