use std::collections::HashMap;

fn helper_a() -> i32 {
    11
}

fn helper_b() -> i32 {
    22
}

fn calc_fee(x: i32) -> i32 {
    let unused_flag = 99;
    let label = "ten";
    let base: i32 = label;
    base + x + helper_a()
}

fn calc_bonus(y: i32) -> i32 {
    y + missing_bonus_rate + helper_b()
}

fn main() {
    let total = calc_fee(5) + calc_bonus(3);
    println!("sum={}", total);
}
