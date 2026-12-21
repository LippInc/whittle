using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

static class Program
{
    static void Main(string[] args)
    {
        var prices = new Dictionary<string, int> { ["kg"] = 3, ["lb"] = 4 };
        var lines = File.ReadAllLines(args[0])
            .Select(l => l.Trim())
            .Where(l => l.Length > 0 && !l.StartsWith('#'));
        var total = 0;
        foreach (var line in lines)
        {
            var parts = line.Split('=');
            if (parts[0] == "unit")
            {
                total += prices[parts[1]];
            }
        }
        Console.WriteLine("total " + total);
    }
}
