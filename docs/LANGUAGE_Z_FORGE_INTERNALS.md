# Language Z (The Forge) Internals & Systems Specification

This document details the mechanics, memory layouts, region arena unwinding, and hardware welding primitives in **Language Z**.

---

## 1. Value Structs & Alignment Primitives (`@align`, `@packed`)

Language Z allows explicit control over contiguous binary memory layouts:

```rust
module z.sys.crypto

// 64-byte aligned SIMD struct
joint Vector512 @align(64) {
    low: u256,
    high: u256
}

// Packed binary network frame
joint PacketHeader @packed {
    magic: u16,
    length: u32,
    checksum: u32
}
```

### Compiler Layout Representation:
When lowered by `z_to_y.py`, struct fields are converted to deterministic word offsets:
* `field_offset(Vector512.low)` $\rightarrow$ `0`
* `field_offset(Vector512.high)` $\rightarrow$ `32`

---

## 2. Region Arenas & Scope Unwinding

Language Z introduces **Region Arenas** (`region Frame { ... }`) for zero-allocation scope memory:

```rust
pub fn process_data(base: *u8) -> u64 {
    region Frame {
        let mut ptr: *u8 = base;
        unsafe {
            ptr = cast<*u8>(base + 64);
        }
    }
    return 0;
}
```

### Lowering to Thin Language Y IR:
The lowerer (`z_to_y.py`) emits `heap_ptr()` checkpoints and `heap_reset()` unwinding calls:

```clay
fn f1(a0) {
  let _region_checkpoint_Frame = heap_ptr()
  let ptr = a0
  ptr = (a0 + 64)
  heap_reset(_region_checkpoint_Frame)
  return 0
}
```

---

## 3. Register & Memory-Mapped I/O Welding (`@mmio`, `@register`)

Language Z allows direct binding to hardware MMIO register addresses:

```rust
module z.driver.uart

@mmio(0x4000C000)
pub reg UART_DR: u32;

pub fn uart_write(ch: u8) {
    UART_DR = cast<u32>(ch);
}
```

### Lowering to Thin Y:
Writes to MMIO registers are lowered to `poke(addr, val)` instructions, and reads are lowered to `peek(addr, 0)` instructions.
