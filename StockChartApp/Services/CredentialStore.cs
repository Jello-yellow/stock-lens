using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace StockChartApp.Services;

public static class CredentialStore
{
    private const string AlpacaTarget = "StockChartApp:Alpaca";
    private const uint CredTypeGeneric = 1;
    private const uint CredPersistLocalMachine = 2;
    private const int ErrorNotFound = 1168;

    public static void SaveAlpaca(string apiKey, string apiSecret)
        => Save(AlpacaTarget, apiKey, apiSecret);

    public static bool TryLoadAlpaca(out string apiKey, out string apiSecret)
        => TryLoad(AlpacaTarget, out apiKey, out apiSecret);

    public static void DeleteAlpaca()
        => Delete(AlpacaTarget);

    internal static void Save(string targetName, string apiKey, string apiSecret)
    {
        if (string.IsNullOrWhiteSpace(apiKey))
        {
            throw new ArgumentException("API key is required.", nameof(apiKey));
        }

        if (string.IsNullOrWhiteSpace(apiSecret))
        {
            throw new ArgumentException("API secret is required.", nameof(apiSecret));
        }

        var payload = JsonSerializer.SerializeToUtf8Bytes(new { apiKey, apiSecret });
        var blob = Marshal.AllocHGlobal(payload.Length);

        try
        {
            Marshal.Copy(payload, 0, blob, payload.Length);

            var credential = new CREDENTIAL
            {
                Type = CredTypeGeneric,
                TargetName = targetName,
                Comment = "StockChartApp Alpaca market data credentials",
                CredentialBlobSize = (uint)payload.Length,
                CredentialBlob = blob,
                Persist = CredPersistLocalMachine,
                UserName = "Alpaca"
            };

            if (!CredWrite(ref credential, 0))
            {
                throw new Win32Exception(
                    Marshal.GetLastWin32Error(),
                    "Could not save credentials to Windows Credential Manager.");
            }
        }
        finally
        {
            Marshal.FreeHGlobal(blob);
        }
    }

    internal static bool TryLoad(string targetName, out string apiKey, out string apiSecret)
    {
        apiKey = string.Empty;
        apiSecret = string.Empty;

        if (!CredRead(targetName, CredTypeGeneric, 0, out var credentialPtr))
        {
            var error = Marshal.GetLastWin32Error();
            if (error == ErrorNotFound)
            {
                return false;
            }

            throw new Win32Exception(
                error,
                "Could not read credentials from Windows Credential Manager.");
        }

        try
        {
            var credential = Marshal.PtrToStructure<CREDENTIAL>(credentialPtr);
            if (credential.CredentialBlob == IntPtr.Zero || credential.CredentialBlobSize == 0)
            {
                return false;
            }

            var payload = new byte[(int)credential.CredentialBlobSize];
            Marshal.Copy(credential.CredentialBlob, payload, 0, payload.Length);

            using var document = JsonDocument.Parse(payload);
            var root = document.RootElement;

            if (!root.TryGetProperty("apiKey", out var keyElement) ||
                !root.TryGetProperty("apiSecret", out var secretElement))
            {
                return false;
            }

            var key = keyElement.GetString();
            var secret = secretElement.GetString();

            if (string.IsNullOrWhiteSpace(key) || string.IsNullOrWhiteSpace(secret))
            {
                return false;
            }

            apiKey = key;
            apiSecret = secret;
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
        catch (InvalidOperationException)
        {
            return false;
        }
        finally
        {
            CredFree(credentialPtr);
        }
    }

    internal static void Delete(string targetName)
    {
        if (CredDelete(targetName, CredTypeGeneric, 0))
        {
            return;
        }

        var error = Marshal.GetLastWin32Error();
        if (error != ErrorNotFound)
        {
            throw new Win32Exception(
                error,
                "Could not delete credentials from Windows Credential Manager.");
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct CREDENTIAL
    {
        public uint Flags;
        public uint Type;

        [MarshalAs(UnmanagedType.LPWStr)]
        public string? TargetName;

        [MarshalAs(UnmanagedType.LPWStr)]
        public string? Comment;

        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public uint CredentialBlobSize;
        public IntPtr CredentialBlob;
        public uint Persist;
        public uint AttributeCount;
        public IntPtr Attributes;

        [MarshalAs(UnmanagedType.LPWStr)]
        public string? TargetAlias;

        [MarshalAs(UnmanagedType.LPWStr)]
        public string? UserName;
    }

    [DllImport("advapi32.dll", EntryPoint = "CredWriteW", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredWrite(ref CREDENTIAL credential, uint flags);

    [DllImport("advapi32.dll", EntryPoint = "CredReadW", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredRead(string targetName, uint type, uint flags, out IntPtr credentialPtr);

    [DllImport("advapi32.dll", EntryPoint = "CredDeleteW", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredDelete(string targetName, uint type, uint flags);

    [DllImport("advapi32.dll")]
    private static extern void CredFree(IntPtr buffer);
}
