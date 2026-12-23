#if NET
// Drop-in compatibility shim so the existing .NET Framework 4.8 C# files compile
// unchanged on .NET 8+ (net8.0-windows) without referencing System.Web.Extensions.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace System.Web.Script.Serialization
{
    public class JavaScriptSerializer
    {
        private static readonly JsonSerializerOptions SerializeOptions = new JsonSerializerOptions
        {
            IncludeFields = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
        };

        private static readonly JsonSerializerOptions DeserializeOptions = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            IncludeFields = true,
            NumberHandling = JsonNumberHandling.AllowReadingFromString
        };

        public int MaxJsonLength { get; set; } = 2097152;

        public string Serialize(object obj)
        {
            string text = obj == null ? "null" : JsonSerializer.Serialize(obj, obj.GetType(), SerializeOptions);
            if (text.Length > MaxJsonLength)
                throw new InvalidOperationException("Error during serialization or deserialization using the JSON JavaScriptSerializer. The length of the string exceeds the value set on the maxJsonLength property.");
            return text;
        }

        public object DeserializeObject(string input)
        {
            if (input == null) throw new ArgumentNullException(nameof(input));
            if (input.Length > MaxJsonLength)
                throw new InvalidOperationException("Error during serialization or deserialization using the JSON JavaScriptSerializer. The length of the string exceeds the value set on the maxJsonLength property.");
            string trimmed = input.Trim().TrimStart('\uFEFF').Trim();
            if (trimmed.Length == 0) return null;
            try
            {
                using (JsonDocument doc = JsonDocument.Parse(trimmed))
                {
                    return ConvertElement(doc.RootElement, useArrayList: false);
                }
            }
            catch (JsonException ex)
            {
                throw new ArgumentException(ex.Message, ex);
            }
        }

        public T Deserialize<T>(string input)
        {
            if (input == null) throw new ArgumentNullException(nameof(input));
            if (input.Length > MaxJsonLength)
                throw new InvalidOperationException("Error during serialization or deserialization using the JSON JavaScriptSerializer. The length of the string exceeds the value set on the maxJsonLength property.");
            string trimmed = input.Trim().TrimStart('\uFEFF').Trim();
            if (trimmed.Length == 0) return default(T);
            Type target = typeof(T);
            try
            {
                if (target == typeof(object) || target == typeof(Dictionary<string, object>) || target == typeof(IDictionary<string, object>))
                {
                    using (JsonDocument doc = JsonDocument.Parse(trimmed))
                    {
                        object converted = ConvertElement(doc.RootElement, useArrayList: true);
                        if (converted == null) return default(T);
                        if (converted is T typed) return typed;
                        throw new InvalidOperationException("JSON root does not match target type " + target.Name + ".");
                    }
                }
                return JsonSerializer.Deserialize<T>(trimmed, DeserializeOptions);
            }
            catch (JsonException ex)
            {
                throw new ArgumentException(ex.Message, ex);
            }
        }

        private static object ConvertElement(JsonElement el, bool useArrayList)
        {
            switch (el.ValueKind)
            {
                case JsonValueKind.Object:
                    var dict = new Dictionary<string, object>();
                    foreach (JsonProperty prop in el.EnumerateObject())
                        dict[prop.Name] = ConvertElement(prop.Value, useArrayList);
                    return dict;
                case JsonValueKind.Array:
                    if (useArrayList)
                    {
                        var list = new ArrayList();
                        foreach (JsonElement item in el.EnumerateArray())
                            list.Add(ConvertElement(item, true));
                        return list;
                    }
                    else
                    {
                        var items = new List<object>();
                        foreach (JsonElement item in el.EnumerateArray())
                            items.Add(ConvertElement(item, false));
                        return items.ToArray();
                    }
                case JsonValueKind.String:
                    return el.GetString();
                case JsonValueKind.Number:
                    if (el.TryGetInt32(out int i32)) return i32;
                    if (el.TryGetInt64(out long i64)) return i64;
                    if (el.TryGetDecimal(out decimal dec)) return dec;
                    return el.GetDouble();
                case JsonValueKind.True:
                    return true;
                case JsonValueKind.False:
                    return false;
                case JsonValueKind.Null:
                case JsonValueKind.Undefined:
                default:
                    return null;
            }
        }
    }
}
#endif
