struct Invoice {
    number: u32,
}

impl Invoice {
    fn total(&self) -> u32 {
        self.number * 2
    }
}

fn audit(inv: &Invoice) -> u32 {
    inv.totl()
}

fn audit_late(inv: &Invoice) -> u32 {
    inv.tally()
}

fn main() {
    let inv = Invoice { number: 7 };
    println!("{} {}", audit(&inv), audit_late(&inv));
}
