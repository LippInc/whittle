pub struct WindowMetrics {
    pub min_width: i32,
    pub margin: i32,
    pub padding: i32,
}

pub fn clamp_margin(input_val: i32, min_bound: i32, max_bound: i32) -> i32 {
    if input_val < min_bound {
        min_bound
    } else if input_val > max_bound {
        max_bound
    } else {
        input_val
    }
}

pub fn sum_input_lines(lines: &[i32]) -> i32 {
    let mut running: i32 = 0;
    for item in lines {
        running += *item as i32;
    }
    running
}

pub fn combine_points(origin: i32, delta: usize) -> i32 {
    let step = delta as i32;
    origin + step
}

pub fn inspect_window(win: &WindowMetrics, extra_offset: i32) -> i32 {
    let base_width = clamp_margin(win.min_width, 10, 1200);
    let inner_space = win.padding * 2 + win.margin * 2;
    let combined_window_margin = base_width + inner_space + in + win.margin + extra_offset;
    combined_window_margin
}
