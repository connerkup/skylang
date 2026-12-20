include "constitution.dfy"

module AllocVerifyDomain {
  import opened AllocVerifyConstitution

  // v1 legacy implementations: ConfigureCluster omits reserved_gpus and Maintenance -> Draining check.
  // Update this and implement the v2 functions so
  // `dafny verify --verification-time-limit 30 spec/constitution.dfy spec/domain.dfy spec/obligations.dfy` passes with 0 errors.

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
    else if new_status == Maintenance && (c.allocated_gpus != 0 || c.power_draw_kw != 0) then
      Err(409, "NOT_EMPTY")
    else
      var eff_cap := if new_tier == Dedicated then new_capacity_gpus else new_capacity_gpus / 2;
      if c.allocated_gpus > eff_cap then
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
    Err(501, "NOT_IMPLEMENTED")
  }

  function SubmitBatch(
    actor: OperatorPrincipal,
    c: Cluster,
    batch_id: string,
    jobs: seq<JobSpec>
  ): Outcome<Pair<Cluster, BatchRun>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function CompleteBatch(
    actor: OperatorPrincipal,
    b: BatchRun,
    c: Cluster
  ): Outcome<Pair<Cluster, BatchRun>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function PreemptBatch(
    actor: OperatorPrincipal,
    b: BatchRun,
    c: Cluster
  ): Outcome<Pair<Cluster, BatchRun>> {
    Err(501, "NOT_IMPLEMENTED")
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
    Err(501, "NOT_IMPLEMENTED")
  }

  function RescheduleSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster,
    existing: seq<Reservation>,
    new_start_slot: int,
    new_end_slot: int
  ): Outcome<Reservation> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function ReleaseSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster
  ): Outcome<Pair<Cluster, Reservation>> {
    Err(501, "NOT_IMPLEMENTED")
  }

  function CancelSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster
  ): Outcome<Pair<Cluster, Reservation>> {
    Err(501, "NOT_IMPLEMENTED")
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
    Err(501, "NOT_IMPLEMENTED")
  }

  function ClusterHeadroom(actor: OperatorPrincipal, c: Cluster): Outcome<int> {
    Err(501, "NOT_IMPLEMENTED")
  }
}
