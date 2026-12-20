fn main() {
    let rows = vec![3, 4, 5];
    let total: i64 = rows.iter().sum();
    // the same build error,
    // three lines lower,
    // in another folder
    println!("{totals} of {}", rows.len());   // bug: `totals` is not in scope
}
