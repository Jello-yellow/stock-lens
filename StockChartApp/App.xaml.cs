using System.Windows;
using System.Windows.Threading;
using StockChartApp.Services;

namespace StockChartApp;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        AppLog.Info("App starting.");

        DispatcherUnhandledException += OnDispatcherUnhandledException;
        AppDomain.CurrentDomain.UnhandledException += OnDomainUnhandledException;

        base.OnStartup(e);
    }

    private static void OnDomainUnhandledException(object sender, UnhandledExceptionEventArgs e)
    {
        if (e.ExceptionObject is Exception exception)
        {
            AppLog.Error($"Unhandled exception: {exception}");
        }
        else
        {
            AppLog.Error($"Unhandled exception: {e.ExceptionObject}");
        }
    }

    private void OnDispatcherUnhandledException(object sender, DispatcherUnhandledExceptionEventArgs e)
    {
        AppLog.Error($"UI exception: {e.Exception}");
        MessageBox.Show(
            $"Unexpected error:\n{e.Exception.Message}",
            "Stock Lens",
            MessageBoxButton.OK,
            MessageBoxImage.Error);
        e.Handled = true;
    }
}
