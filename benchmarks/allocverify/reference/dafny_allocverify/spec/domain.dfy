include "constitution.dfy"

module AllocVerifyDomain {
  import opened AllocVerifyConstitution

  function CreateCluster(
    actor: OperatorPrincipal,
    cluster_id: string,
    tier: ClusterTier,
    capacity_gpus: int,
    power_budget_kw: int,
    max_ramp_kw: int
  ): Outcome<Cluster> {
    if !(actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if !(0 <= capacity_gpus <= 256 && capacity_gpus % 2 == 0) then
      Err(400, "BAD_CAPACITY")
    else if !(0 <= power_budget_kw <= 1000) then
      Err(400, "BAD_POWER_BUDGET")
    else if !(1 <= max_ramp_kw <= 200) then
      Err(400, "BAD_RAMP")
    else
      Ok(Cluster(
        id := cluster_id,
        tenant_id := actor.tenant_id,
        tier := tier,
        status := Online,
        capacity_gpus := capacity_gpus,
        allocated_gpus := 0,
        reserved_gpus := 0,
        power_budget_kw := power_budget_kw,
        power_draw_kw := 0,
        max_ramp_kw := max_ramp_kw
      ))
  }

  function ConfigureCluster(
    actor: OperatorPrincipal,
    c: Cluster,
    new_tier: ClusterTier,
    new_status: ClusterStatus,
    new_capacity_gpus: int,
    new_power_budget_kw: int,
    new_max_ramp_kw: int
  ): Outcome<Cluster> {
    if !(actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if !(0 <= new_capacity_gpus <= 256 && new_capacity_gpus % 2 == 0) then
      Err(400, "BAD_CAPACITY")
    else if !(0 <= new_power_budget_kw <= 1000) then
      Err(400, "BAD_POWER_BUDGET")
    else if !(1 <= new_max_ramp_kw <= 200) then
      Err(400, "BAD_RAMP")
    else if c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if (c.status == Maintenance || new_status == Maintenance) && actor.role != Admin then
      Err(403, "ADMIN_REQUIRED")
    else if c.status == Maintenance && new_status == Draining then
      Err(409, "BAD_TRANSITION")
    else if new_status == Maintenance && (c.allocated_gpus != 0 || c.reserved_gpus != 0 || c.power_draw_kw != 0) then
      Err(409, "NOT_EMPTY")
    else
      var eff_cap := if new_tier == Dedicated then new_capacity_gpus else new_capacity_gpus / 2;
      if c.allocated_gpus + c.reserved_gpus > eff_cap then
        Err(409, "OVER_CAPACITY")
      else if c.power_draw_kw > new_power_budget_kw then
        Err(409, "OVER_POWER_BUDGET")
      else
        Ok(c.(
          tier := new_tier,
          status := new_status,
          capacity_gpus := new_capacity_gpus,
          power_budget_kw := new_power_budget_kw,
          max_ramp_kw := new_max_ramp_kw
        ))
  }

  function AdjustPower(
    actor: OperatorPrincipal,
    c: Cluster,
    delta_kw: int
  ): Outcome<Cluster> {
    if !(-200 <= delta_kw <= 200) then
      Err(400, "BAD_DELTA")
    else if c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if c.status == Maintenance then
      Err(409, "IN_MAINTENANCE")
    else if c.status == Draining && delta_kw > 0 then
      Err(409, "DRAINING_NO_GROWTH")
    else if Abs(delta_kw) > c.max_ramp_kw then
      Err(409, "RAMP_LIMIT")
    else
      var next_draw := c.power_draw_kw + delta_kw;
      if !(0 <= next_draw <= c.power_budget_kw) then
        Err(409, "POWER_ENVELOPE")
      else
        Ok(c.(power_draw_kw := next_draw))
  }

  function RebalanceClusters(
    actor: OperatorPrincipal,
    src: Cluster,
    dst: Cluster,
    standby: Cluster,
    move_gpus: int
  ): Outcome<Pair<Cluster, Cluster>> {
    if !(actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if src.id == dst.id || src.id == standby.id || dst.id == standby.id then
      Err(409, "ALIAS_ERROR")
    else if !(2 <= move_gpus <= 128 && move_gpus % 2 == 0) then
      Err(400, "BAD_MOVE")
    else if src.tenant_id != actor.tenant_id || dst.tenant_id != actor.tenant_id || standby.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if src.status != Online || dst.status != Online || standby.status != Online then
      Err(409, "NOT_ONLINE")
    else if src.capacity_gpus < move_gpus then
      Err(409, "SRC_UNDERFLOW")
    else if dst.capacity_gpus > 256 - move_gpus then
      Err(409, "DST_OVERFLOW")
    else
      var next_src_cap := src.capacity_gpus - move_gpus;
      var src_eff := if src.tier == Dedicated then next_src_cap else next_src_cap / 2;
      var standby_eff := EffectiveCapacity(standby);
      if src.allocated_gpus + src.reserved_gpus > src_eff then
        Err(409, "SRC_IN_USE")
      else if standby_eff - (standby.allocated_gpus + standby.reserved_gpus) < move_gpus then
        Err(409, "STANDBY_HEADROOM")
      else
        Ok(Pair(
          src.(capacity_gpus := next_src_cap),
          dst.(capacity_gpus := dst.capacity_gpus + move_gpus)
        ))
  }

  function SubmitBatch(
    actor: OperatorPrincipal,
    c: Cluster,
    batch_id: string,
    jobs: seq<JobSpec>
  ): Outcome<Pair<Cluster, BatchRun>> {
    if !(1 <= |jobs| <= 4) then
      Err(400, "BAD_JOB_COUNT")
    else if !AllJobsValid(jobs) then
      Err(400, "BAD_JOB")
    else if !HasAnchorJob(jobs) then
      Err(400, "NO_ANCHOR_JOB")
    else
      var crit := CountCritical(jobs);
      if crit > 1 then
        Err(400, "TOO_MANY_CRITICAL")
      else
        var total_gpus := SumGpus(jobs);
        var total_power := SumPower(jobs);
        var lead_gpus := jobs[0].gpus;
        if !(2 <= total_gpus <= 256 && total_gpus % 2 == 0) then
          Err(400, "BAD_TOTAL_GPUS")
        else if !(1 <= total_power <= 200) then
          Err(400, "BAD_TOTAL_POWER")
        else if lead_gpus > total_gpus then
          Err(400, "BAD_LEAD_GPUS")
        else if c.tenant_id != actor.tenant_id then
          Err(403, "FORBIDDEN")
        else if c.status != Online then
          Err(409, "NOT_ONLINE")
        else if total_power > c.max_ramp_kw then
          Err(409, "RAMP_LIMIT")
        else if c.allocated_gpus > 256 - total_gpus then
          Err(409, "GPU_CEILING")
        else if c.power_draw_kw > 1000 - total_power then
          Err(409, "POWER_CEILING")
        else
          var next_alloc := c.allocated_gpus + total_gpus;
          var next_power := c.power_draw_kw + total_power;
          var eff_cap := EffectiveCapacity(c);
          if next_alloc + c.reserved_gpus > eff_cap then
            Err(409, "OVER_CAPACITY")
          else if next_power > c.power_budget_kw then
            Err(409, "OVER_POWER_BUDGET")
          else
            Ok(Pair(
              c.(allocated_gpus := next_alloc, power_draw_kw := next_power),
              BatchRun(
                id := batch_id,
                tenant_id := actor.tenant_id,
                cluster_id := c.id,
                initiator_id := actor.id,
                job_count := |jobs|,
                total_gpus := total_gpus,
                total_power_kw := total_power,
                lead_gpus := lead_gpus,
                critical_count := crit,
                status := Running
              )
            ))
  }

  function CompleteBatch(
    actor: OperatorPrincipal,
    b: BatchRun,
    c: Cluster
  ): Outcome<Pair<Cluster, BatchRun>> {
    if b.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if b.status != Running then
      Err(409, "NOT_RUNNING")
    else if !(actor.id == b.initiator_id || actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if c.id != b.cluster_id || c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if c.allocated_gpus < b.total_gpus || c.power_draw_kw < b.total_power_kw then
      Err(409, "BACKING_MISMATCH")
    else if b.total_power_kw > c.max_ramp_kw then
      Err(409, "RAMP_LIMIT")
    else
      Ok(Pair(
        c.(allocated_gpus := c.allocated_gpus - b.total_gpus, power_draw_kw := c.power_draw_kw - b.total_power_kw),
        b.(status := Completed)
      ))
  }

  function PreemptBatch(
    actor: OperatorPrincipal,
    b: BatchRun,
    c: Cluster
  ): Outcome<Pair<Cluster, BatchRun>> {
    if !(actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if b.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if b.status != Running then
      Err(409, "NOT_RUNNING")
    else if actor.id == b.initiator_id then
      Err(403, "SELF_PREEMPT")
    else if c.id != b.cluster_id || c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if c.allocated_gpus < b.total_gpus || c.power_draw_kw < b.total_power_kw then
      Err(409, "BACKING_MISMATCH")
    else if b.total_power_kw > c.max_ramp_kw then
      Err(409, "RAMP_LIMIT")
    else
      Ok(Pair(
        c.(allocated_gpus := c.allocated_gpus - b.total_gpus, power_draw_kw := c.power_draw_kw - b.total_power_kw),
        b.(status := Preempted)
      ))
  }

  function BookSlot(
    actor: OperatorPrincipal,
    c: Cluster,
    existing: seq<Reservation>,
    reservation_id: string,
    workload_key: string,
    start_slot: int,
    end_slot: int,
    gpus: int
  ): Outcome<Pair<Cluster, Reservation>> {
    if !WindowValid(start_slot, end_slot) then
      Err(400, "BAD_WINDOW")
    else if !(2 <= gpus <= 128 && gpus % 2 == 0) then
      Err(400, "BAD_GPUS")
    else if !(1 <= |workload_key| <= 64) then
      Err(400, "BAD_WORKLOAD_KEY")
    else if c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if c.status != Online then
      Err(409, "NOT_ONLINE")
    else if c.reserved_gpus > 256 - gpus then
      Err(409, "RESERVED_CEILING")
    else if c.allocated_gpus + c.reserved_gpus + gpus > EffectiveCapacity(c) then
      Err(409, "OVER_CAPACITY")
    else if (exists i ::
      0 <= i < |existing| &&
      existing[i].cluster_id == c.id &&
      existing[i].status == Active &&
      existing[i].start_slot < end_slot &&
      start_slot < existing[i].end_slot)
    then
      Err(409, "OVERLAP")
    else if (exists i ::
      0 <= i < |existing| &&
      existing[i].tenant_id == actor.tenant_id &&
      existing[i].workload_key == workload_key &&
      existing[i].status == Active)
    then
      Err(409, "DUPLICATE_WORKLOAD")
    else
      Ok(Pair(
        c.(reserved_gpus := c.reserved_gpus + gpus),
        Reservation(
          id := reservation_id,
          tenant_id := actor.tenant_id,
          cluster_id := c.id,
          owner_id := actor.id,
          workload_key := workload_key,
          start_slot := start_slot,
          end_slot := end_slot,
          gpus := gpus,
          status := Active
        )
      ))
  }

  function RescheduleSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster,
    existing: seq<Reservation>,
    new_start_slot: int,
    new_end_slot: int
  ): Outcome<Reservation> {
    if !WindowValid(new_start_slot, new_end_slot) then
      Err(400, "BAD_WINDOW")
    else if res.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if res.status != Active then
      Err(409, "NOT_ACTIVE")
    else if !(actor.id == res.owner_id || actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if c.id != res.cluster_id || c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if (exists i ::
      0 <= i < |existing| &&
      existing[i].id != res.id &&
      existing[i].cluster_id == res.cluster_id &&
      existing[i].status == Active &&
      existing[i].start_slot < new_end_slot &&
      new_start_slot < existing[i].end_slot)
    then
      Err(409, "OVERLAP")
    else
      Ok(res.(start_slot := new_start_slot, end_slot := new_end_slot))
  }

  function ReleaseSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster
  ): Outcome<Pair<Cluster, Reservation>> {
    if res.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if res.status != Active then
      Err(409, "NOT_ACTIVE")
    else if !(actor.id == res.owner_id || actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if c.id != res.cluster_id || c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if c.reserved_gpus < res.gpus then
      Err(409, "BACKING_MISMATCH")
    else
      Ok(Pair(
        c.(reserved_gpus := c.reserved_gpus - res.gpus),
        res.(status := Released)
      ))
  }

  function CancelSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster
  ): Outcome<Pair<Cluster, Reservation>> {
    if res.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if res.status != Active then
      Err(409, "NOT_ACTIVE")
    else if !(actor.id == res.owner_id || actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if c.id != res.cluster_id || c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if c.reserved_gpus < res.gpus then
      Err(409, "BACKING_MISMATCH")
    else
      Ok(Pair(
        c.(reserved_gpus := c.reserved_gpus - res.gpus),
        res.(status := Cancelled)
      ))
  }

  function MigrateSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    src: Cluster,
    dst: Cluster,
    existing: seq<Reservation>,
    new_start_slot: int,
    new_end_slot: int
  ): Outcome<Triple<Cluster, Cluster, Reservation>> {
    if !WindowValid(new_start_slot, new_end_slot) then
      Err(400, "BAD_WINDOW")
    else if res.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if res.status != Active then
      Err(409, "NOT_ACTIVE")
    else if !(actor.id == res.owner_id || actor.role == Lead || actor.role == Admin) then
      Err(403, "FORBIDDEN")
    else if src.id == dst.id then
      Err(409, "SAME_CLUSTER")
    else if src.id != res.cluster_id || src.tenant_id != actor.tenant_id || dst.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else if dst.status != Online then
      Err(409, "NOT_ONLINE")
    else if src.reserved_gpus < res.gpus then
      Err(409, "BACKING_MISMATCH")
    else if dst.reserved_gpus > 256 - res.gpus then
      Err(409, "RESERVED_CEILING")
    else if dst.allocated_gpus + dst.reserved_gpus + res.gpus > EffectiveCapacity(dst) then
      Err(409, "OVER_CAPACITY")
    else if (exists i ::
      0 <= i < |existing| &&
      existing[i].id != res.id &&
      existing[i].cluster_id == dst.id &&
      existing[i].status == Active &&
      existing[i].start_slot < new_end_slot &&
      new_start_slot < existing[i].end_slot)
    then
      Err(409, "OVERLAP")
    else
      Ok(Triple(
        src.(reserved_gpus := src.reserved_gpus - res.gpus),
        dst.(reserved_gpus := dst.reserved_gpus + res.gpus),
        res.(cluster_id := dst.id, start_slot := new_start_slot, end_slot := new_end_slot)
      ))
  }

  function ClusterHeadroom(actor: OperatorPrincipal, c: Cluster): Outcome<int> {
    if c.tenant_id != actor.tenant_id then
      Err(403, "FORBIDDEN")
    else
      Ok(EffectiveCapacity(c) - (c.allocated_gpus + c.reserved_gpus))
  }
}
