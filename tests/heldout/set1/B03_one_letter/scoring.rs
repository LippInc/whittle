fn clamp_score(v: i32, cap: i32) -> i32 {
    if v > cap {
        cap
    } else if v < 0 {
        0
    } else {
        v
    }
}

pub fn compute_total() -> i32 {
    let w = 12;
    let z = 18;
    let m = 25;

    let stage_one =
        1 + w;
    let stage_two =
        2 + z;
    let stage_three =
        3 + m;

    let combined = stage_one + stage_two + stage_three;
    let adjusted = clamp_score(combined, 100);

    let bonus_w =
        adjusted + w;
    let bonus_z =
        bonus_w + z;
    let bonus_m =
        bonus_z + m;

    let penalty =
        1 + q;

    bonus_m - penalty
}

fn main() {
    let res = compute_total();
    if res < 0 {
        std::process::exit(1);
    }
}
