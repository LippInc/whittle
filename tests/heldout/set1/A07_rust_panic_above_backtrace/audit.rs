use std::env;
use std::fs;

#[inline(never)]
fn abort_audit(reason: &str) -> ! {
    panic!("{}", reason);
}

fn check_pool_stream(text: &str) {
    let mut saw_header = false;
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let parts: Vec<&str> = line.split_whitespace().collect();
        match parts.as_slice() {
            ["POOL", _name] => {
                saw_header = true;
            }
            _ if !saw_header => {
                abort_audit("pool entry precedes POOL header");
            }
            ["ASSET", _sym, amt] => {
                if amt.parse::<i64>().is_err() {
                    abort_audit("malformed ASSET integer");
                }
            }
            ["RESERVE_BPS", bps] => {
                match bps.parse::<i64>() {
                    Ok(v) if v < 0 => abort_audit("negative reserve ratio in pool"),
                    Ok(_) => {}
                    Err(_) => abort_audit("malformed RESERVE_BPS integer"),
                }
            }
            _ => abort_audit("unknown pool directive"),
        }
    }
    if !saw_header {
        abort_audit("stream contains no POOL header");
    }
}

fn main() {
    let args: Vec<String> = env::args().collect();
    let content = fs::read_to_string(&args[1]).expect("read input");
    check_pool_stream(&content);
}
