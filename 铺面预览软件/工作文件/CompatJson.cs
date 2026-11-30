#if MODERN_DOTNET
using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;

[assembly: System.Runtime.Versioning.SupportedOSPlatform("windows10.0.17763")]

// Preserve the established untyped KSON object model when moving the WPF
// application from .NET Framework to the self-contained .NET runtime.
namespace System.Web.Script.Serialization
{
    public sealed class JavaScriptSerializer
    {
        public int MaxJsonLength { get; set; } = 2097152;
        private static readonly JsonSerializerOptions Options = CreateOptions();
        private static JsonSerializerOptions CreateOptions()
        {
            var value = new JsonSerializerOptions { IncludeFields = true, PropertyNameCaseInsensitive = true, MaxDepth = 128 };
            value.Converters.Add(new UntypedConverter());
            return value;
        }
        private void Check(string text)
        {
            if (text == null) throw new ArgumentNullException(nameof(text));
            if (text.Length > MaxJsonLength) throw new ArgumentException("JSON 内容超过允许长度。");
        }
        public string Serialize(object value)
        {
            string text = JsonSerializer.Serialize(value, Options);
            Check(text); return text;
        }
        public T Deserialize<T>(string text)
        {
            Check(text);
            try { return JsonSerializer.Deserialize<T>(text, Options); }
            catch (JsonException error) { throw new ArgumentException("JSON 内容无效：" + error.Message, error); }
        }
        public object Deserialize(string text, Type type)
        {
            Check(text);
            try { return JsonSerializer.Deserialize(text, type, Options); }
            catch (JsonException error) { throw new ArgumentException("JSON 内容无效：" + error.Message, error); }
        }
        public object DeserializeObject(string text) { return Deserialize<object>(text); }
        private sealed class UntypedConverter : JsonConverter<object>
        {
            public override object Read(ref Utf8JsonReader reader, Type type, JsonSerializerOptions options)
            {
                using (var document = JsonDocument.ParseValue(ref reader)) return Convert(document.RootElement);
            }
            private static object Convert(JsonElement element)
            {
                switch (element.ValueKind)
                {
                    case JsonValueKind.Object:
                        var map = new Dictionary<string, object>();
                        foreach (var item in element.EnumerateObject()) map[item.Name] = Convert(item.Value);
                        return map;
                    case JsonValueKind.Array:
                        var list = new List<object>();
                        foreach (var item in element.EnumerateArray()) list.Add(Convert(item));
                        return list.ToArray();
                    case JsonValueKind.String: return element.GetString();
                    case JsonValueKind.Number:
                        int integer; long large;
                        if (element.TryGetInt32(out integer)) return integer;
                        if (element.TryGetInt64(out large)) return large;
                        return element.GetDouble();
                    case JsonValueKind.True: return true;
                    case JsonValueKind.False: return false;
                    default: return null;
                }
            }
            public override void Write(Utf8JsonWriter writer, object value, JsonSerializerOptions options)
            {
                if (value == null) { writer.WriteNullValue(); return; }
                if (value.GetType() == typeof(object)) { writer.WriteStartObject(); writer.WriteEndObject(); return; }
                JsonSerializer.Serialize(writer, value, value.GetType(), options);
            }
        }
    }
}
#endif
