using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;

static class Program
{
    static int Main(string[] args)
    {
        var lines = File.ReadAllLines(args[0])
            .Select(l => l.Trim())
            .Where(l => l.Length > 0 && !l.StartsWith('#'))
            .ToList();

        var checks = new List<Task>();
        foreach (var line in lines)
        {
            var parts = line.Split('=');
            checks.Add(Task.Run(() => Check(parts[0], parts[1])));
        }

        try
        {
            Task.WaitAll(checks.ToArray());
        }
        catch (AggregateException agg)
        {
            // the batch is rejected as a whole: every bad line is reported
            throw new AggregateException("batch rejected", agg.InnerExceptions);
        }
        Console.WriteLine("batch ok: " + lines.Count + " lines");
        return 0;
    }

    static void Check(string key, string value)
    {
        if (key == "days" && !int.TryParse(value, out _))
        {
            throw new FormatException("days is not a number: " + value);
        }
        if (key == "unit" && value != "kg")
        {
            throw new InvalidOperationException("unknown unit " + value);
        }
    }
}
