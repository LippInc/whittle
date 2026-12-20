fn main() {
    let rows: Vec<&str> = vec!["3", "4", "5"];
    let count: usize = rows.len();
    let label: String = count;   // bug: usize does not fit String
    println!("{label} of {rows:?}");
}
