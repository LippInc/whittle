fn main() {
    let rows = vec![3, 4, 5];
    let total: i64 = rows.iter().sum();
    let label: String = total;   // bug: i64 does not fit String
    println!("{label}");
}
