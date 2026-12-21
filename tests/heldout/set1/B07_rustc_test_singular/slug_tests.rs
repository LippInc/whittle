pub fn slugify(input: &str) -> String {
    let mut out = String::new();
    for ch in input.trim().chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
        } else if ch == ' ' || ch == '_' || ch == '-' {
            out.push('-');
        }
    }
    // Bug: only collapses one pass of "--", leaving "--" on "---"
    out.replace("--", "-")
}

#[test]
fn test_lowercase_words() {
    assert_eq!(slugify("Hello World"), "hello-world");
}

#[test]
fn test_underscores() {
    assert_eq!(slugify("rust_lang_2026"), "rust-lang-2026");
}

#[test]
fn test_trim_outer_spaces() {
    assert_eq!(slugify("  clean title  "), "clean-title");
}

#[test]
fn test_double_dash() {
    assert_eq!(slugify("alpha--beta"), "alpha-beta");
}

#[test]
fn test_triple_dash() {
    assert_eq!(slugify("alpha---beta"), "alpha-beta");
}
