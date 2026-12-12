import type { LangTemplate } from "./types";

export const FORGE_TEMPLATES: LangTemplate[] = [
  {
    id: "clearing-fee",
    name: "Clearing Fee Ratio (.z)",
    description: "Constructive ratio lemma proving 0 <= (amount * bps) / 10000 <= amount.",
    code: `fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{
  let fee: Quantity = (amount * bps) / 10000;
  return fee;
}
`,
  },
  {
    id: "crate-packing",
    name: "Crate Packing & Tier Quote (.z)",
    description: "Verified logistics compute kernels from grid_control_tower/packing.z.",
    code: `module helios.packing

pub fn pack_crates(units: i64, unit_weight_kg: i64, max_crate_kg: i64) -> i64
  requires units >= 1 && units <= 10000 && unit_weight_kg >= 1 && unit_weight_kg <= 10000 && max_crate_kg >= unit_weight_kg && max_crate_kg <= 100000
  ensures result >= 1 && result <= units
{
  let eff_cap: i64 = max_crate_kg / unit_weight_kg;
  return ((units - 1) / eff_cap) + 1;
}

pub fn tier_quote_minor(units: i64, unit_price_minor: i64, discount_bps: i64) -> i64
  requires units >= 1 && units <= 10000 && unit_price_minor >= 1 && unit_price_minor <= 50000000 && discount_bps >= 0 && discount_bps <= 2500
  ensures result >= 0 && result <= units * unit_price_minor
{
  let gross: i64 = units * unit_price_minor;
  let discount: i64 = (gross * discount_bps) / 10000;
  return gross - discount;
}
`,
  },
  {
    id: "region-mmio",
    name: "Packed Struct, Region & MMIO (.z)",
    description: "Low-level struct offsets, region arena checkpoints, and MMIO register writes lowered to Clay.",
    code: `module z.driver.uart

joint PacketHeader @packed {
  magic: u16
  length: u32
  checksum: u32
}

@mmio(0x4000C000)
pub reg UART_DR: u32;

pub fn uart_emit(ch: u8) -> i64
  requires ch >= 0 && ch <= 255
  ensures result >= 0 && result <= 255
{
  region Frame {
    UART_DR = ch;
  }
  return ch;
}
`,
  },
  {
    id: "buggy-div",
    name: "Fail-Closed Division Bug (.z)",
    description: "Unguarded divisor triggers LZF001 verification halt.",
    code: `fn unsafe_split(total: i64, parts: i64) -> i64
  requires total >= 0 && total <= 10000
  ensures result >= 0
{
  // BUG: missing \`parts >= 1\` guard allows parts == 0
  return total / parts;
}
`,
  },
];

export const CLAY_TEMPLATES: LangTemplate[] = [
  {
    id: "available-call2",
    name: "Call2 Thin Frame (.ly)",
    description: "Classic sealed Medusa Call2 function returning 42.",
    code: `fn available(a0, a1) {
  return (a0 - a1)
}

fn main() {
  return available(50, 8)
}
`,
  },
  {
    id: "sum-loop",
    name: "Fuel-Bounded Loop & Ensure (.ly)",
    description: "Iterative sum with precondition guard and VM stdout.",
    code: `fn sum_to(n) {
  ensure n >= 1 else reject("NON_POSITIVE")
  let total = 0
  let i = 1
  while i <= n {
    total += i
    i += 1
  }
  print(total)
  return total
}

fn main() {
  return sum_to(10)
}
`,
  },
  {
    id: "arena-heap",
    name: "Linear Heap Arena (.ly)",
    description: "Manual heap_ptr / mem_alloc / poke / peek / heap_reset word memory.",
    code: `fn write_read(val) {
  let cp = heap_ptr()
  let ptr = mem_alloc(3)
  poke(ptr, 0, 111)
  poke(ptr, 8, val)
  let out = peek(ptr, 8)
  print(out)
  heap_reset(cp)
  return out
}
`,
  },
];
