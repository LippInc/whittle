interface Cell { name: string; count: number }

function total(cells: Cell[]): number {
  let sum = 0;
  for (const c of cells) { sum += c.count; }
  return sum;
}

// the same type error,
// three lines lower,
// in another folder
const rows: Cell[] = [{ name: "bolt", count: "3" }];   // bug A: a string where a number goes
console.log(total(rows));
