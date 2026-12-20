using System;

var rows = new[] { 3, 4, 5 };
var total = 0;
foreach (var r in rows) { total += r; }
string label = total;   // bug: int does not fit string
Console.WriteLine($"total is {label}");
