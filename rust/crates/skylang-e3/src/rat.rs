//! Exact rational arithmetic matching Python `fractions.Fraction(str(x))`.

use std::ops::{Add, Mul};

fn gcd(mut a: i128, mut b: i128) -> i128 {
    a = a.abs();
    b = b.abs();
    while b != 0 {
        let r = a % b;
        a = b;
        b = r;
    }
    if a == 0 {
        1
    } else {
        a
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Rat {
    pub num: i128,
    pub den: i128,
}

impl Rat {
    pub fn zero() -> Self {
        Self { num: 0, den: 1 }
    }

    pub fn new(mut num: i128, mut den: i128) -> Result<Self, String> {
        if den == 0 {
            return Err("division by zero in Rat".to_string());
        }
        if den < 0 {
            num = -num;
            den = -den;
        }
        if num == 0 {
            return Ok(Self { num: 0, den: 1 });
        }
        let g = gcd(num, den);
        Ok(Self {
            num: num / g,
            den: den / g,
        })
    }

    pub fn parse(raw: &str) -> Result<Self, String> {
        let s = raw.trim();
        if s.is_empty() {
            return Err("empty rational".to_string());
        }
        if let Some((a, b)) = s.split_once('/') {
            let num: i128 = a
                .trim()
                .parse()
                .map_err(|_| format!("invalid numerator in {raw:?}"))?;
            let den: i128 = b
                .trim()
                .parse()
                .map_err(|_| format!("invalid denominator in {raw:?}"))?;
            return Self::new(num, den);
        }
        if let Some((whole, frac)) = s.split_once('.') {
            let neg = whole.starts_with('-');
            let w_digits = whole.trim_start_matches(['+', '-']);
            if !w_digits.chars().all(|c| c.is_ascii_digit())
                || !frac.chars().all(|c| c.is_ascii_digit())
            {
                return Err(format!("invalid decimal rational {raw:?}"));
            }
            let combined = format!("{}{}", if w_digits.is_empty() { "0" } else { w_digits }, frac);
            let mut num: i128 = combined
                .parse()
                .map_err(|_| format!("overflow parsing decimal {raw:?}"))?;
            if neg {
                num = -num;
            }
            let den = 10i128
                .checked_pow(frac.len() as u32)
                .ok_or_else(|| format!("decimal precision overflow in {raw:?}"))?;
            return Self::new(num, den);
        }
        let num: i128 = s
            .parse()
            .map_err(|_| format!("invalid integer rational {raw:?}"))?;
        Ok(Self { num, den: 1 })
    }

    pub fn is_zero(self) -> bool {
        self.num == 0
    }

    pub fn is_neg(self) -> bool {
        self.num < 0
    }

    pub fn is_non_neg(self) -> bool {
        self.num >= 0
    }
}

impl Add for Rat {
    type Output = Result<Self, String>;

    fn add(self, rhs: Self) -> Self::Output {
        let num = self
            .num
            .checked_mul(rhs.den)
            .and_then(|a| rhs.num.checked_mul(self.den).and_then(|b| a.checked_add(b)))
            .ok_or_else(|| "rational addition overflow".to_string())?;
        let den = self
            .den
            .checked_mul(rhs.den)
            .ok_or_else(|| "rational denominator overflow".to_string())?;
        Self::new(num, den)
    }
}

impl Mul for Rat {
    type Output = Result<Self, String>;

    fn mul(self, rhs: Self) -> Self::Output {
        let num = self
            .num
            .checked_mul(rhs.num)
            .ok_or_else(|| "rational multiply overflow".to_string())?;
        let den = self
            .den
            .checked_mul(rhs.den)
            .ok_or_else(|| "rational denominator overflow".to_string())?;
        Self::new(num, den)
    }
}
