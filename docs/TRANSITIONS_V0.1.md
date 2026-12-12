# Verified Transitions and Patches — v0.1

**Status: design spec. Nothing in this document is enforced.**

Depends on: [`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md), [`NATIVE_PATCHES_V0.1.md`](NATIVE_PATCHES_V0.1.md).

---

## 1. Why this exists

Database migrations are traditionally imperative, unverified, and error-prone. Migrating schemas can easily lead to data loss or violate invariants on existing production rows.

Language X treats database state transitions as first-class, verifiable operations. Instead of outsourcing migrations to third-party tools or writing raw SQL scripts, the craftsman declares a **transition** block inside the specification. 

For complex data backfills or platform-specific storage updates, the craftsman can use **`patch`** blocks directly inside the transition, keeping the escape hatch familiar and integrated.

---

## 2. Declaring a Transition

A `transition` specifies a named migration step. It maps the schema of a previous version to the new version:

```text
transition UpgradeInventoryV1ToV2 {
  onMigrate {
    // 1. Safe backfill: populating new field from existing data
    for each User u {
      u.fullName = u.firstName + " " + u.lastName
    }
    
    // 2. Escape hatch patch for complex or target-specific migrations
    patch {
      Postgres {
        -- Custom SQL command to update legacy indexes or table structures
        ALTER TABLE users ALTER COLUMN phone TYPE VARCHAR(20);
      }
      Python {
        # Custom python utility to run external migration checks
        import auth_migrator
        auth_migrator.migrate_salts()
      }
    }
  }
}
```

---

## 3. Strict Compile-Time Constraints

* **Completeness**: If the transition block uses a `patch` block, it must supply implementations for all declared target `fabrics` (just like a standard contract `patch` block).
* **Scope**: Inside `onMigrate`, statements can read the old database state and write to the new database state. The compiler checks that all new non-nullable fields are fully populated by the end of the transition block.
* **Fail-Closed Renames**: If the compiler detects a field deletion and addition (which might be a rename), it halts compilation unless a transition block explicitly maps the data (e.g. `u.newField = u.oldField`) or a `@rename` mark is provided.

---

## 4. Verification and Invariant Safety

To guarantee database consistency across versions, the compiler subjects the transition to SMT verification:

* **Invariant Preservation**: Z3 proves that for any valid database state satisfying version 1's invariants, executing the `onMigrate` block produces a database state that satisfies all of version 2's invariants.
* **If Proof Fails**: If a transition block could result in an invariant violation (e.g., leaving a new constraint unmet on some rows), compilation halts with a detailed diagnostic pointing to the failing invariant.
