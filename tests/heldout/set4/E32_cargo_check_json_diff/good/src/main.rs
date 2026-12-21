fn helper_a() -> i32 {
    10
}

fn helper_b() -> i32 {
    20
}

fn calc_fee(x: i32) -> i32 {
    let base = x + helper_a();
    base
}

fn calc_bonus(y: i32) -> i32 {
    y + helper_b()
}

fn main() {
    let total = calc_fee(5) + calc_bonus(3);
    println!("{}", total);
}
