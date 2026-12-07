// Inspect compiled call sites without running Steam, the game, or ETW.
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Reflection.Emit;

static class PingDiagnosticILHarness {
    static int OperandLength(OperandType operand, byte[] il, int offset) {
        switch (operand) {
            case OperandType.InlineNone: return 0;
            case OperandType.ShortInlineBrTarget:
            case OperandType.ShortInlineI:
            case OperandType.ShortInlineVar: return 1;
            case OperandType.InlineVar: return 2;
            case OperandType.InlineI8:
            case OperandType.InlineR: return 8;
            case OperandType.InlineSwitch: return 4 + 4 * BitConverter.ToInt32(il, offset);
            default: return 4;
        }
    }

    static int Calls(MethodInfo caller, MethodInfo target) {
        var opcodes = new Dictionary<ushort, OpCode>();
        foreach (FieldInfo field in typeof(OpCodes).GetFields(BindingFlags.Public | BindingFlags.Static)) {
            var opcode = (OpCode)field.GetValue(null);
            opcodes[unchecked((ushort)opcode.Value)] = opcode;
        }
        byte[] il = caller.GetMethodBody().GetILAsByteArray();
        int calls = 0;
        for (int position = 0; position < il.Length;) {
            ushort value = il[position++];
            if (value == 0xfe) value = (ushort)(0xfe00 | il[position++]);
            OpCode opcode = opcodes[value];
            if (opcode == OpCodes.Call && BitConverter.ToInt32(il, position) == target.MetadataToken) calls++;
            position += OperandLength(opcode.OperandType, il, position);
        }
        return calls;
    }

    static int Main(string[] args) {
        if (args.Length != 2) return 2;
        try {
            Type helper = Assembly.LoadFrom(args[0]).GetType("TrackerSteamPeers", true);
            const BindingFlags flags = BindingFlags.Static | BindingFlags.NonPublic;
            MethodInfo target = helper.GetMethod("TracePing", flags);
            bool diagnostic = args[1] == "diagnostic";
            foreach (string name in new[] { "Main", "AvatarUpdate", "UnregisterPing" }) {
                int calls = Calls(helper.GetMethod(name, flags), target);
                if (diagnostic ? calls == 0 : calls != 0) {
                    Console.Error.WriteLine("Unexpected checkpoint calls in " + name + ": " + calls);
                    return 1;
                }
            }
            return 0;
        } catch (Exception error) {
            Console.Error.WriteLine(error.GetType().Name);
            return 1;
        }
    }
}
