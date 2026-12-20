using System;

var rows = new[] { 3, 4, 5 };
var total = 0;
foreach (var r in rows) { total += r; }
// the same build error,
// three lines lower,
// in another folder
Console.WriteLine($"total is {totals}");   // bug: totals does not exist
