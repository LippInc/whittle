fn main() {
    let rows: Vec<&str> = vec!["3", "4", "5"];
    let count: usize = rows.len();
    let label: String = total.to_string();   // bug: `total` does not exist
    println!("{label} of {count}");
}
