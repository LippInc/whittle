fn fee(subtotal: i32) -> i32 {
    subtotal + 2
}

fn bonus(points: i32) -> i32 {
    points * 2
}

fn main() {
    println!("fee {} bonus {}", fee(10), bonus(10));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fee_adds_flat_two() {
        assert_eq!(fee(10), 12);
    }

    #[test]
    fn bonus_doubles_points() {
        assert_eq!(bonus(10), 20);
    }
}
