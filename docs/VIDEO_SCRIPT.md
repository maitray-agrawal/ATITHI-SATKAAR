# ATITHI-SATKAAR (अतिथि-सत्कार) — Demo Video Script

**Title:** ATITHI-SATKAAR (अतिथि-सत्कार) — Winter Event Resilience & Intelligent Seating System  
**Track:** Shaadi Seating Solver  
**Tagline:** *When the plan breaks, fix the problem, not the entire plan.*

---

### Scene 1 — Introduction & Scale (0:00 – 0:25)
- Show the **ATITHI-SATKAAR (अतिथि-सत्कार)** dashboard loaded with the 400-guest, 42-table (420 seats) synthetic Shaadi event.
- Point out the three zones on the floor map: **Heater Zone A** (16 tables), **Heater Zone B** (14 tables), and **Courtyard Edge** (12 cold tables).
- Highlight large families (>10) automatically split into `<= 10` blocks, warmth needs, accessible seat counts, and incompatibility rules.

### Scene 2 — Initial Lexicographic Solve (0:25 – 0:50)
- Click **Run Initial Solve**.
- Show the **Solver Stage Telemetry** panel:
  - `stage1_warmth` -> `OPTIMAL`, `0` warmth-needing guests at cold tables.
  - `stage1_preferences` -> `OPTIMAL`, minimal preference penalties.
  - `stage2_seating` -> `OPTIMAL`, all 400 guests assigned seats `1..10`, total time well within the 20 s budget.

### Scene 3 — Live Check-Ins & Winter Disruption (0:50 – 1:25)
- Click **Break Zone A Heater** (which locks checked-in and seated guests on sample tables and turns Heater Zone A off).
- Point out the red risk badges on Zone A tables where warmth-needing elders are suddenly sitting in the cold.
- Click a table in the **Table Inspector** to show locked (`CHECKED_IN` / `SEATED`) guests vs unlocked (`ASSIGNED`) guests.

### Scene 4 — Minimal-Disruption Repair (1:25 – 1:55)
- Click **Run Repair Solve**.
- Show the 4-stage Repair telemetry:
  1. `stage1_warmth` rescues unlocked warmth-needing elders from cold Zone A into warm Zone B.
  2. `stage1_moves` minimizes existing guests moved—swapping only the unlocked Zone B blocks needed, leaving unmoved guests in their exact tables and seats.
  3. `stage1_preferences` optimizes remaining soft wishes.
  4. `stage2_seating` preserves exact seat numbers for all unmoved guests.

### Scene 5 — Planner-Only Single-Guest Unlock & Failure Safety (1:55 – 2:30)
- Toggle role to **Volunteer** and show that clicking **Unlock (1)** is blocked—only a **Planner** can unlock a locked guest, one guest at a time with an audit reason.
- Switch back to **Planner**, unlock one guest, and re-run repair.
- Optionally demonstrate **Block T05 Ramp** with a locked accessible guest on T05 to show `INFEASIBLE` reporting while the existing valid plan stays intact.
- Close on the tagline: **ATITHI-SATKAAR — When the plan breaks, fix the problem, not the entire plan.**
