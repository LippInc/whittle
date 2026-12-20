fn main() {
    let rows = vec![3, 4, 5];
    let picked = rows[7];   // bug: index 7, len 3
    println!("{picked}");
}
