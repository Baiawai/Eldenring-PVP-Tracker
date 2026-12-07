// JSON for the fixed, local Steam-helper protocol. Avoid the System.Web
// serializer: its runtime initialization can leave a packaged worker spinning.
using System;
using System.Collections;
using System.Globalization;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;

internal static class TrackerJson {
    const int MaxDepth = 64;

    internal static string Serialize(object value) {
        var result = new StringBuilder();
        Append(result, value, 0);
        return result.ToString();
    }

    static void StringValue(StringBuilder result, string value) {
        result.Append('"');
        for (int i = 0; i < value.Length; i++) {
            char ch = value[i];
            switch (ch) {
                case '"': result.Append("\\\""); break;
                case '\\': result.Append("\\\\"); break;
                case '\b': result.Append("\\b"); break;
                case '\f': result.Append("\\f"); break;
                case '\n': result.Append("\\n"); break;
                case '\r': result.Append("\\r"); break;
                case '\t': result.Append("\\t"); break;
                default:
                    // JSON escapes preserve valid supplementary characters.
                    // Replace unpaired surrogates as the old UTF-8 output did;
                    // letting them reach Python breaks later UTF-8 storage.
                    if (Char.IsSurrogate(ch) &&
                        !(Char.IsHighSurrogate(ch) && i + 1 < value.Length && Char.IsLowSurrogate(value[i + 1]))) {
                        result.Append("\\ufffd");
                    } else if (ch < 0x20 || Char.IsSurrogate(ch)) {
                        result.Append("\\u");
                        result.Append(((int)ch).ToString("x4", CultureInfo.InvariantCulture));
                        if (Char.IsHighSurrogate(ch)) {
                            result.Append("\\u");
                            result.Append(((int)value[++i]).ToString("x4", CultureInfo.InvariantCulture));
                        }
                    } else result.Append(ch);
                    break;
            }
        }
        result.Append('"');
    }

    static void Append(StringBuilder result, object value, int depth) {
        if (depth > MaxDepth) throw new InvalidOperationException("JSON nesting too deep");
        if (value == null) { result.Append("null"); return; }
        var text = value as string;
        if (text != null) { StringValue(result, text); return; }
        if (value is bool) { result.Append((bool)value ? "true" : "false"); return; }
        if (value.GetType().IsEnum || value is IDictionary)
            throw new InvalidOperationException("Unsupported JSON protocol value");
        switch (Type.GetTypeCode(value.GetType())) {
            case TypeCode.Byte: case TypeCode.SByte: case TypeCode.Int16: case TypeCode.UInt16:
            case TypeCode.Int32: case TypeCode.UInt32: case TypeCode.Int64: case TypeCode.UInt64:
            case TypeCode.Decimal:
                result.Append(((IFormattable)value).ToString(null, CultureInfo.InvariantCulture)); return;
            case TypeCode.Single:
                float single = (float)value;
                if (Single.IsNaN(single) || Single.IsInfinity(single)) throw new InvalidOperationException("Invalid JSON number");
                result.Append(single.ToString("R", CultureInfo.InvariantCulture)); return;
            case TypeCode.Double:
                double number = (double)value;
                if (Double.IsNaN(number) || Double.IsInfinity(number)) throw new InvalidOperationException("Invalid JSON number");
                result.Append(number.ToString("R", CultureInfo.InvariantCulture)); return;
        }
        var items = value as IEnumerable;
        if (items != null) {
            result.Append('[');
            bool first = true;
            foreach (object item in items) {
                if (!first) result.Append(',');
                first = false;
                Append(result, item, depth + 1);
            }
            result.Append(']');
            return;
        }
        Type type = value.GetType();
        // The helper emits C# anonymous records, not arbitrary objects. Keeping
        // this boundary strict prevents accidental serialization of internals.
        if (!Attribute.IsDefined(type, typeof(CompilerGeneratedAttribute), false) ||
            type.Name.IndexOf("AnonymousType", StringComparison.Ordinal) < 0)
            throw new InvalidOperationException("Unsupported JSON protocol value");
        result.Append('{');
        bool firstProperty = true;
        foreach (PropertyInfo property in type.GetProperties(BindingFlags.Instance | BindingFlags.Public)) {
            if (!property.CanRead || property.GetIndexParameters().Length != 0)
                throw new InvalidOperationException("Unsupported JSON protocol property");
            if (!firstProperty) result.Append(',');
            firstProperty = false;
            StringValue(result, property.Name);
            result.Append(':');
            Append(result, property.GetValue(value, null), depth + 1);
        }
        result.Append('}');
    }
}
