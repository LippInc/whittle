use calc::add;

fn mul(a: i32, b: i32) -> i32 {
    a * b
}

#[test]
fn add_two_numbers() {
    assert_eq!(add(2, 3), 6);
}

#[test]
fn mul_by_zero() {
    assert_eq!(mul(5, 0), 1);
}

#[test]
fn mul_identity() {
    assert_eq!(mul(3, 1), 3);
}