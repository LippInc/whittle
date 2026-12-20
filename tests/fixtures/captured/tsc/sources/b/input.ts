interface Cell { name: string; count: number }

function total(cells: Cell[]): number {
  let sum = 0;
  for (const c of cells) { sum += c.conut; }   // bug B: `conut` is not a property of Cell
  return sum;
}

const rows: Cell[] = [{ name: "bolt", count: 3 }];
console.log(total(rows));
