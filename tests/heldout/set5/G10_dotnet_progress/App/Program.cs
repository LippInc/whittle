using System;
using System.IO;

class Program
{
    static void Main(string[] args)
    {
        var lines = File.ReadAllLines(args[0]);
        int total = 0;
        for (int i = 0; i < lines.Length; i++)
        {
            var s = lines[i].Trim();
            Console.WriteLine($"item {i + 1}/{lines.Length}: {s}");
            if (int.TryParse(s, out var v))
            {
                total += v;
            }
            else
            {
                throw new InvalidDataException($"bad amount '{s}' at item {i + 1} of {lines.Length}");
            }
        }
        Console.WriteLine($"total {total} over {lines.Length} items");
    }
}