using System;

var rows = new[] { 3, 4, 5 };
var total = 0;
foreach (var r in rows) { total += r; }
Console.WriteLine($"total is {totals}");   // bug: totals does not exist
