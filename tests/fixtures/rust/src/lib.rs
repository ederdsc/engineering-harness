pub fn total(a: i32, b: i32) -> i32 {
    a + b
}

#[cfg(test)]
mod tests {
    use super::total;

    #[test]
    fn adds_inputs() {
        assert_eq!(total(2, 3), 5);
    }
}
