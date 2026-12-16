using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text.Json;
using System.Windows;
using Microsoft.Web.WebView2.Core;
using StockChartApp.Services;

namespace StockChartApp;

/// <summary>
/// Stock Lens shell: starts the bundled Python learning backend, shows the unified
/// web UI in WebView2, and bridges the optional Alpaca 1-minute live chart.
/// </summary>
public partial class MainWindow : Window
{
    private readonly AlpacaMarketDataService _market = new();
    private readonly CancellationTokenSource _lifetimeCts = new();

    private Process? _backend;
    private string _baseUrl = string.Empty;
    private string _currentLiveSymbol = string.Empty;
    private int _liveLoadId;

    public MainWindow()
    {
        InitializeComponent();

        _market.StatusChanged += message => RunOnUi(() => PushJs("app.onLiveStatus", message));
        _market.StreamError += message => RunOnUi(() => PushJs("app.onLiveError", message));
        _market.TradeReceived += OnTradeReceived;
        _market.BarReceived += OnBarReceived;
    }

    private async void Window_Loaded(object sender, RoutedEventArgs e)
    {
        try
        {
            AppLog.Info("Stock Lens starting.");
            SplashText.Text = "Starting the learning engine...";
            await StartBackendAsync();
            SplashText.Text = "Loading interface...";
            await InitializeWebViewAsync();
            AppLog.Info("Stock Lens ready.");
        }
        catch (Exception ex)
        {
            AppLog.Error($"Startup failed: {ex}");
            SplashText.Text = "Could not start Stock Lens:\n" + ex.Message;
            MessageBox.Show(
                "Stock Lens could not start.\n\n" + ex.Message + "\n\nDetails are in " + AppLog.FilePath,
                "Stock Lens",
                MessageBoxButton.OK,
                MessageBoxImage.Error);
        }
    }

    private void Window_Closing(object? sender, CancelEventArgs e)
    {
        AppLog.Info("Stock Lens closing.");
        _lifetimeCts.Cancel();
        try
        {
            _market.Dispose();
        }
        catch
        {
            // Ignore shutdown failures.
        }

        StopBackend();
        _lifetimeCts.Dispose();
    }

    // ------------------------------------------------------------------ backend process
    private async Task StartBackendAsync()
    {
        var baseDir = AppContext.BaseDirectory;
        var webRoot = Path.Combine(baseDir, "wwwroot");
        var backendDir = Path.Combine(baseDir, "backend");

        if (!Directory.Exists(backendDir))
        {
            throw new FileNotFoundException("Backend files are missing.", backendDir);
        }

        if (!File.Exists(Path.Combine(webRoot, "index.html")))
        {
            throw new FileNotFoundException("Web UI files are missing.", webRoot);
        }

        var dataDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "StockChartApp");
        Directory.CreateDirectory(dataDir);
        var dbPath = Path.Combine(dataDir, "stock_lens.db");

        var port = GetFreePort();
        _baseUrl = $"http://127.0.0.1:{port}";

        var candidates = new List<string>();
        var envPython = Environment.GetEnvironmentVariable("STOCKLENS_PYTHON");
        if (!string.IsNullOrWhiteSpace(envPython))
        {
            candidates.Add(envPython);
        }

        candidates.Add("python");
        candidates.Add("py");

        var lastError = "Python was not found on PATH.";
        foreach (var python in candidates)
        {
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = python,
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                psi.ArgumentList.Add("-m");
                psi.ArgumentList.Add("backend.server");
                psi.ArgumentList.Add("--port");
                psi.ArgumentList.Add(port.ToString(CultureInfo.InvariantCulture));
                psi.ArgumentList.Add("--db");
                psi.ArgumentList.Add(dbPath);
                psi.ArgumentList.Add("--web-root");
                psi.ArgumentList.Add(webRoot);

                var proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
                proc.OutputDataReceived += (_, args) =>
                {
                    if (!string.IsNullOrEmpty(args.Data))
                    {
                        AppLog.Info("[backend] " + args.Data);
                    }
                };
                proc.ErrorDataReceived += (_, args) =>
                {
                    if (!string.IsNullOrEmpty(args.Data))
                    {
                        AppLog.Error("[backend] " + args.Data);
                    }
                };

                if (!proc.Start())
                {
                    continue;
                }

                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();
                _backend = proc;
                AppLog.Info($"Started Python backend '{python}' (pid {proc.Id}) at {_baseUrl}, database {dbPath}");

                if (await WaitForBackendAsync(_baseUrl, proc))
                {
                    return;
                }

                lastError = "The backend did not become ready. Exit code: " +
                            (proc.HasExited ? proc.ExitCode.ToString(CultureInfo.InvariantCulture) : "still running");
                StopBackend();
            }
            catch (Exception ex)
            {
                lastError = ex.Message;
                StopBackend();
            }
        }

        throw new InvalidOperationException(
            "Could not start the Python backend. Install Python 3 with the packages listed in backend/requirements.txt, " +
            "or set STOCKLENS_PYTHON to python.exe. " + lastError);
    }

    private static async Task<bool> WaitForBackendAsync(string baseUrl, Process proc)
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(3) };
        var deadline = DateTime.UtcNow.AddSeconds(30);

        while (DateTime.UtcNow < deadline)
        {
            if (proc.HasExited)
            {
                return false;
            }

            try
            {
                using var response = await http.GetAsync(baseUrl + "/api/health");
                if (response.IsSuccessStatusCode)
                {
                    return true;
                }
            }
            catch
            {
                // Backend is still starting.
            }

            await Task.Delay(350);
        }

        return false;
    }

    private void StopBackend()
    {
        var proc = _backend;
        _backend = null;
        if (proc is null)
        {
            return;
        }

        try
        {
            if (!proc.HasExited)
            {
                proc.Kill(entireProcessTree: true);
            }
        }
        catch
        {
            // Process may already be gone.
        }

        try
        {
            proc.Dispose();
        }
        catch
        {
            // Ignore dispose failures.
        }
    }

    private static int GetFreePort()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        listener.Stop();
        return port;
    }

    // ------------------------------------------------------------------ web view
    private async Task InitializeWebViewAsync()
    {
        var userDataFolder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "StockChartApp",
            "StockLensWebView");
        Directory.CreateDirectory(userDataFolder);

        var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: userDataFolder);
        await ChartWebView.EnsureCoreWebView2Async(environment);

        ChartWebView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
        ChartWebView.CoreWebView2.Settings.IsStatusBarEnabled = false;
        ChartWebView.CoreWebView2.WebMessageReceived += OnWebMessageReceived;

        var navigation = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

        void OnNavigationCompleted(object? sender, CoreWebView2NavigationCompletedEventArgs args)
        {
            ChartWebView.NavigationCompleted -= OnNavigationCompleted;
            navigation.TrySetResult(args.IsSuccess);
        }

        ChartWebView.NavigationCompleted += OnNavigationCompleted;
        ChartWebView.CoreWebView2.Navigate(_baseUrl + "/");

        var loaded = await navigation.Task.WaitAsync(TimeSpan.FromSeconds(30));
        if (!loaded)
        {
            throw new InvalidOperationException("The Stock Lens page did not load.");
        }

        ChartWebView.Visibility = Visibility.Visible;
        SplashPanel.Visibility = Visibility.Collapsed;
        AppLog.Info("WebView2 loaded the Stock Lens UI.");
    }

    private async void OnWebMessageReceived(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        try
        {
            using var document = JsonDocument.Parse(e.WebMessageAsJson);
            var root = document.RootElement;
            var type = root.TryGetProperty("type", out var typeElement) ? typeElement.GetString() : null;

            string GetStr(string name) =>
                root.TryGetProperty(name, out var element) && element.ValueKind == JsonValueKind.String
                    ? element.GetString() ?? string.Empty
                    : string.Empty;

            switch (type)
            {
                case "alpaca-load":
                    await LoadLiveChartAsync(GetStr("symbol"), GetStr("feed"), GetStr("apiKey"), GetStr("apiSecret"));
                    break;

                case "alpaca-stop":
                    await _market.StopStreamingAsync();
                    PushJs("app.onLiveStatus", "Stopped live stream.");
                    break;

                case "alpaca-has-creds":
                    var hasCreds = false;
                    try
                    {
                        hasCreds = CredentialStore.TryLoadAlpaca(out _, out _);
                    }
                    catch (Exception ex)
                    {
                        AppLog.Error($"Could not read saved Alpaca credentials: {ex.Message}");
                    }

                    PushJs("app.onAlpacaHasCreds", hasCreds);
                    break;
            }
        }
        catch (Exception ex)
        {
            AppLog.Error($"Could not read a web message: {ex.Message}");
        }
    }

    // ------------------------------------------------------------------ Alpaca live chart
    private async Task LoadLiveChartAsync(string symbol, string feed, string apiKey, string apiSecret)
    {
        symbol = (symbol ?? string.Empty).Trim().ToUpperInvariant();
        feed = string.Equals(feed, "sip", StringComparison.OrdinalIgnoreCase) ? "sip" : "iex";

        if (string.IsNullOrWhiteSpace(symbol))
        {
            PushJs("app.onLiveError", "Select a stock first.");
            return;
        }

        if (string.IsNullOrWhiteSpace(apiKey) || string.IsNullOrWhiteSpace(apiSecret))
        {
            try
            {
                if (!CredentialStore.TryLoadAlpaca(out var savedKey, out var savedSecret))
                {
                    PushJs("app.onLiveError",
                        "Enter your Alpaca API key and secret key. Free keys work on the IEX feed.");
                    return;
                }

                apiKey = savedKey;
                apiSecret = savedSecret;
            }
            catch (Exception ex)
            {
                PushJs("app.onLiveError", "Could not read saved Alpaca keys: " + ex.Message);
                return;
            }
        }

        var loadId = ++_liveLoadId;
        try
        {
            PushJs("app.onLiveStatus", $"Loading {symbol} 1-minute history ({feed.ToUpperInvariant()})...");
            await _market.StopStreamingAsync();

            var bars = await _market.GetMinuteBarsAsync(symbol, feed, apiKey, apiSecret, _lifetimeCts.Token);
            if (loadId != _liveLoadId)
            {
                return;
            }

            if (bars.Count == 0)
            {
                PushJs("app.onLiveError", $"No 1-minute bars returned for {symbol} on the {feed.ToUpperInvariant()} feed.");
                return;
            }

            try
            {
                CredentialStore.SaveAlpaca(apiKey, apiSecret);
                AppLog.Info("Saved Alpaca credentials to Windows Credential Manager.");
            }
            catch (Exception saveException)
            {
                AppLog.Error($"Could not save Alpaca credentials: {saveException.Message}");
            }

            _currentLiveSymbol = symbol;

            var payload = new
            {
                symbol,
                feed = feed.ToUpperInvariant(),
                bars = bars.Select(bar => new
                {
                    time = bar.Time.ToUnixTimeSeconds(),
                    open = bar.Open,
                    high = bar.High,
                    low = bar.Low,
                    close = bar.Close,
                    volume = bar.Volume
                })
            };

            PushJs("app.onLiveHistory", payload);
            PushJs("app.onAlpacaHasCreds", true);
            PushJs("app.onLiveStatus", $"Loaded {bars.Count} bars. Connecting to live stream...");

            await _market.StartStreamingAsync(symbol, feed, apiKey, apiSecret);
        }
        catch (OperationCanceledException)
        {
            // App is closing.
        }
        catch (Exception ex)
        {
            AppLog.Error($"Live chart load failed: {ex.Message}");
            if (loadId == _liveLoadId)
            {
                PushJs("app.onLiveError", ex.Message);
            }
        }
    }

    private void OnTradeReceived(Models.TradeUpdate trade)
    {
        RunOnUi(() =>
        {
            if (!string.Equals(trade.Symbol, _currentLiveSymbol, StringComparison.OrdinalIgnoreCase))
            {
                return;
            }

            PushJs("app.onLiveTrade", new
            {
                price = trade.Price,
                size = trade.Size,
                time = trade.Time.ToUnixTimeSeconds()
            });
        });
    }

    private void OnBarReceived(string symbol, Models.Bar bar)
    {
        RunOnUi(() =>
        {
            if (!string.Equals(symbol, _currentLiveSymbol, StringComparison.OrdinalIgnoreCase))
            {
                return;
            }

            PushJs("app.onLiveBar", new
            {
                time = bar.Time.ToUnixTimeSeconds(),
                open = bar.Open,
                high = bar.High,
                low = bar.Low,
                close = bar.Close,
                volume = bar.Volume
            });
        });
    }

    private async void PushJs(string functionName, object? argument)
    {
        try
        {
            if (ChartWebView.CoreWebView2 is null)
            {
                return;
            }

            var json = JsonSerializer.Serialize(argument);
            await ChartWebView.CoreWebView2.ExecuteScriptAsync(
                $"window.{functionName} && window.{functionName}({json});");
        }
        catch (Exception ex)
        {
            AppLog.Error($"Web script call failed: {ex.Message}");
        }
    }

    private void RunOnUi(Action action)
    {
        if (Dispatcher.CheckAccess())
        {
            action();
        }
        else
        {
            _ = Dispatcher.InvokeAsync(action);
        }
    }
}
