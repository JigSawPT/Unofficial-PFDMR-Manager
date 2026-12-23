using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;

namespace PFDMHeadset {
    // The USB driver is installed with administrator rights from a folder the user can write to. Before Windows is asked
    // to elevate, every file of the driver package is compared with the SHA-256 this version ships with.
    // Text files (.ps1, .inf) are hashed with LF line endings so a Windows checkout does not change the answer.
    // A test keeps these values equal to the files in the repository.
    internal static class DriverIntegrity {
        internal const string Script = @".tools\pfdm-driver\install-pfdm-driver.ps1";
        internal const string Package = @".tools\pfdm-driver\extracted\PFDM adb driver\";
        internal static readonly KeyValuePair<string, string>[] Expected = {
            new KeyValuePair<string, string>(@".tools\pfdm-driver\install-pfdm-driver.ps1", "61f18fa60b509178e5f5cdb1d93eadd64dafa2820bc583811798a5a16988dfeb"),
            new KeyValuePair<string, string>(@".tools\pfdm-driver\extracted\PFDM adb driver\yvr_winusb.inf", "d20ffa96ff1ea4ed83f62f2c1ff28c8a2ae0874578e901ff1b75613f312611cf"),
            new KeyValuePair<string, string>(@".tools\pfdm-driver\extracted\PFDM adb driver\yvrwinusba64.cat", "9a10a2f58bfb0db86e17db1e3568e3282ca808044489f851de7cdd65b10ede07"),
            new KeyValuePair<string, string>(@".tools\pfdm-driver\extracted\PFDM adb driver\amd64\WdfCoInstaller01009.dll", "77a911e2fa3312dd0b2d0325a68a0c22ff4c205aea9d7d42866a6c3dfa2a2f92"),
            new KeyValuePair<string, string>(@".tools\pfdm-driver\extracted\PFDM adb driver\amd64\winusbcoinstaller2.dll", "9a6f6248a973b8866f861247ecb89873065e0f463dd4fab3e9aab4cb2af96e78")
        };

        internal static string Hash(string path, byte[] bytes) {
            string extension = Path.GetExtension(path).ToLowerInvariant();
            if (extension == ".ps1" || extension == ".inf") {
                List<byte> plain = new List<byte>(bytes.Length);
                for (int i = 0; i < bytes.Length; i++) { if (bytes[i] == 13 && i + 1 < bytes.Length && bytes[i + 1] == 10) continue; plain.Add(bytes[i]); }
                bytes = plain.ToArray();
            }
            using (SHA256 sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
        }

        // The first file that is missing or differs, or null when the whole package is the shipped one.
        internal static string FirstMismatch(string root, KeyValuePair<string, string>[] expected, Func<string, byte[]> read) {
            foreach (KeyValuePair<string, string> item in expected) {
                byte[] bytes;
                try { bytes = read(Path.Combine(root, item.Key)); } catch (Exception) { return item.Key; }
                if (bytes == null || Hash(item.Key, bytes) != item.Value) return item.Key;
            }
            return null;
        }

        internal static string FirstMismatch(string root) { return FirstMismatch(root, Expected, File.ReadAllBytes); }

        internal static bool SelfCheck() {
            byte[] text = Encoding.ASCII.GetBytes("one\r\ntwo\r\n"), lf = Encoding.ASCII.GetBytes("one\ntwo\n");
            KeyValuePair<string, string>[] one = { new KeyValuePair<string, string>("a.inf", Hash("a.inf", lf)), new KeyValuePair<string, string>("b.cat", Hash("b.cat", text)) };
            Func<byte[], Func<string, byte[]>> files = delegate(byte[] cat) { return delegate(string path) { return path.EndsWith("a.inf") ? text : path.EndsWith("b.cat") ? cat : null; }; };
            byte[] changed = (byte[])text.Clone(); changed[0] ^= 1;
            return Hash("a.inf", text) == Hash("a.inf", lf) && Hash("b.cat", text) != Hash("b.cat", lf) &&
                FirstMismatch("R", one, files(text)) == null && FirstMismatch("R", one, files(changed)) == "b.cat" &&
                FirstMismatch("R", one, delegate(string path) { throw new FileNotFoundException(path); }) == "a.inf";
        }
    }
}
