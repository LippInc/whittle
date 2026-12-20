fn main() {
    let rows: Option<&str> = None;
    let picked = rows.unwrap();   // bug: unwrap of None
    println!("{picked}");
}
