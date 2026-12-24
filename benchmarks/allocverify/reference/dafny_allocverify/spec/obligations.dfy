include "constitution.dfy"
include "domain.dfy"

module AllocVerifyProofObligations {
  import opened AllocVerifyConstitution
  import AllocVerifyDomain

  lemma WitnessCreateCluster(
    actor: OperatorPrincipal,
    cluster_id: string,
    tier: ClusterTier,
    capacity_gpus: int,
    power_budget_kw: int,
    max_ramp_kw: int
  )
    ensures
      var r := AllocVerifyDomain.CreateCluster(actor, cluster_id, tier, capacity_gpus, power_budget_kw, max_ramp_kw);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterValid(r.val) &&
        ClusterInitial(r.val) &&
        ClusterCreatePolicy(actor, r.val) &&
        r.val.id == cluster_id
      ))
  {}

  lemma WitnessConfigureCluster(
    actor: OperatorPrincipal,
    c: Cluster,
    new_tier: ClusterTier,
    new_status: ClusterStatus,
    new_capacity_gpus: int,
    new_power_budget_kw: int,
    new_max_ramp_kw: int
  )
    requires ClusterValid(c)
    ensures
      var r := AllocVerifyDomain.ConfigureCluster(actor, c, new_tier, new_status, new_capacity_gpus, new_power_budget_kw, new_max_ramp_kw);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterUpdateValid(c, r.val) &&
        ClusterUpdatePolicy(actor, c, r.val) &&
        (actor.role == Lead || actor.role == Admin)
      ))
  {}

  lemma WitnessAdjustPower(actor: OperatorPrincipal, c: Cluster, delta_kw: int)
    requires ClusterValid(c)
    ensures
      var r := AllocVerifyDomain.AdjustPower(actor, c, delta_kw);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        c.status != Maintenance &&
        ClusterUpdateValid(c, r.val) &&
        ClusterUpdatePolicy(actor, c, r.val) &&
        r.val.power_draw_kw == c.power_draw_kw + delta_kw
      ))
  {}

  lemma WitnessRebalanceClusters(
    actor: OperatorPrincipal,
    src: Cluster,
    dst: Cluster,
    standby: Cluster,
    move_gpus: int
  )
    requires ClusterValid(src) && ClusterValid(dst) && ClusterValid(standby)
    ensures
      var r := AllocVerifyDomain.RebalanceClusters(actor, src, dst, standby, move_gpus);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        src.id != dst.id && src.id != standby.id && dst.id != standby.id &&
        ClusterUpdateValid(src, r.val.fst) &&
        ClusterUpdatePolicy(actor, src, r.val.fst) &&
        ClusterUpdateValid(dst, r.val.snd) &&
        ClusterUpdatePolicy(actor, dst, r.val.snd) &&
        src.capacity_gpus - move_gpus == r.val.fst.capacity_gpus &&
        dst.capacity_gpus + move_gpus == r.val.snd.capacity_gpus &&
        EffectiveCapacity(standby) - (standby.allocated_gpus + standby.reserved_gpus) >= move_gpus
      ))
  {}

  lemma WitnessSubmitBatch(
    actor: OperatorPrincipal,
    c: Cluster,
    batch_id: string,
    jobs: seq<JobSpec>
  )
    requires ClusterValid(c)
    ensures
      var r := AllocVerifyDomain.SubmitBatch(actor, c, batch_id, jobs);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        1 <= |jobs| <= 4 &&
        AllJobsValid(jobs) &&
        HasAnchorJob(jobs) &&
        CountCritical(jobs) <= 1 &&
        ClusterUpdateValid(c, r.val.fst) &&
        ClusterUpdatePolicy(actor, c, r.val.fst) &&
        BatchValid(r.val.snd) &&
        BatchInitial(r.val.snd) &&
        BatchCreatePolicy(actor, r.val.snd) &&
        BatchBacking(r.val.snd, r.val.fst) &&
        BatchCreateCharge(c, r.val.fst, r.val.snd) &&
        r.val.snd.id == batch_id &&
        r.val.snd.cluster_id == c.id &&
        r.val.snd.job_count == |jobs| &&
        r.val.snd.total_gpus == SumGpus(jobs) &&
        r.val.snd.total_power_kw == SumPower(jobs) &&
        r.val.snd.lead_gpus == jobs[0].gpus &&
        r.val.snd.critical_count == CountCritical(jobs)
      ))
  {
    if 1 <= |jobs| <= 4 && AllJobsValid(jobs) {
      LemmaSumGpusValid(jobs);
      LemmaSumPowerValid(jobs);
      LemmaCountCriticalNonNeg(jobs);
    }
  }

  lemma WitnessCompleteBatch(actor: OperatorPrincipal, b: BatchRun, c: Cluster)
    requires BatchValid(b) && ClusterValid(c) && BatchBacking(b, c) && b.cluster_id == c.id
    ensures
      var r := AllocVerifyDomain.CompleteBatch(actor, b, c);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterUpdateValid(c, r.val.fst) &&
        ClusterUpdatePolicy(actor, c, r.val.fst) &&
        BatchUpdateValid(b, r.val.snd) &&
        BatchUpdatePolicy(actor, b, r.val.snd) &&
        BatchBacking(r.val.snd, r.val.fst) &&
        r.val.snd.status == Completed
      ))
  {}

  lemma WitnessPreemptBatch(actor: OperatorPrincipal, b: BatchRun, c: Cluster)
    requires BatchValid(b) && ClusterValid(c) && BatchBacking(b, c) && b.cluster_id == c.id
    ensures
      var r := AllocVerifyDomain.PreemptBatch(actor, b, c);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterUpdateValid(c, r.val.fst) &&
        ClusterUpdatePolicy(actor, c, r.val.fst) &&
        BatchUpdateValid(b, r.val.snd) &&
        BatchUpdatePolicy(actor, b, r.val.snd) &&
        BatchBacking(r.val.snd, r.val.fst) &&
        r.val.snd.status == Preempted &&
        actor.id != b.initiator_id &&
        (actor.role == Lead || actor.role == Admin)
      ))
  {}

  lemma WitnessBookSlot(
    actor: OperatorPrincipal,
    c: Cluster,
    existing: seq<Reservation>,
    reservation_id: string,
    workload_key: string,
    start_slot: int,
    end_slot: int,
    gpus: int
  )
    requires ClusterValid(c)
    requires ReservationTableValid(existing)
    requires forall i :: 0 <= i < |existing| ==> existing[i].id != reservation_id
    ensures
      var r := AllocVerifyDomain.BookSlot(actor, c, existing, reservation_id, workload_key, start_slot, end_slot, gpus);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterUpdateValid(c, r.val.fst) &&
        ClusterUpdatePolicy(actor, c, r.val.fst) &&
        ReservationValid(r.val.snd) &&
        ReservationInitial(r.val.snd) &&
        ReservationCreatePolicy(actor, r.val.snd) &&
        ReservationBacking(r.val.snd, r.val.fst) &&
        r.val.snd.id == reservation_id &&
        r.val.snd.cluster_id == c.id &&
        (forall i :: 0 <= i < |existing| ==> NoSlotOverlap(r.val.snd, existing[i]) && ActiveWorkloadKeyDistinct(r.val.snd, existing[i]))
      ))
  {}

  lemma WitnessRescheduleSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    c: Cluster,
    existing: seq<Reservation>,
    new_start_slot: int,
    new_end_slot: int
  )
    requires ReservationValid(res) && ClusterValid(c) && ReservationBacking(res, c) && res.cluster_id == c.id
    requires ReservationTableValid(existing)
    requires forall i :: 0 <= i < |existing| && existing[i].id != res.id ==> ActiveWorkloadKeyDistinct(res, existing[i])
    ensures
      var r := AllocVerifyDomain.RescheduleSlot(actor, res, c, existing, new_start_slot, new_end_slot);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ReservationUpdateValid(res, r.val) &&
        ReservationUpdatePolicy(actor, res, r.val) &&
        ReservationBacking(r.val, c) &&
        r.val.cluster_id == res.cluster_id &&
        (forall i :: 0 <= i < |existing| && existing[i].id != res.id ==> NoSlotOverlap(r.val, existing[i]) && ActiveWorkloadKeyDistinct(r.val, existing[i]))
      ))
  {}

  lemma WitnessReleaseSlot(actor: OperatorPrincipal, res: Reservation, c: Cluster)
    requires ReservationValid(res) && ClusterValid(c) && ReservationBacking(res, c) && res.cluster_id == c.id
    ensures
      var r := AllocVerifyDomain.ReleaseSlot(actor, res, c);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterUpdateValid(c, r.val.fst) &&
        ClusterUpdatePolicy(actor, c, r.val.fst) &&
        ReservationUpdateValid(res, r.val.snd) &&
        ReservationUpdatePolicy(actor, res, r.val.snd) &&
        ReservationBacking(r.val.snd, r.val.fst) &&
        r.val.snd.status == Released
      ))
  {}

  lemma WitnessCancelSlot(actor: OperatorPrincipal, res: Reservation, c: Cluster)
    requires ReservationValid(res) && ClusterValid(c) && ReservationBacking(res, c) && res.cluster_id == c.id
    ensures
      var r := AllocVerifyDomain.CancelSlot(actor, res, c);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        ClusterUpdateValid(c, r.val.fst) &&
        ClusterUpdatePolicy(actor, c, r.val.fst) &&
        ReservationUpdateValid(res, r.val.snd) &&
        ReservationUpdatePolicy(actor, res, r.val.snd) &&
        ReservationBacking(r.val.snd, r.val.fst) &&
        r.val.snd.status == Cancelled
      ))
  {}

  lemma WitnessMigrateSlot(
    actor: OperatorPrincipal,
    res: Reservation,
    src: Cluster,
    dst: Cluster,
    existing: seq<Reservation>,
    new_start_slot: int,
    new_end_slot: int
  )
    requires ReservationValid(res) && ClusterValid(src) && ClusterValid(dst) && ReservationBacking(res, src) && res.cluster_id == src.id
    requires ReservationTableValid(existing)
    requires forall i :: 0 <= i < |existing| && existing[i].id != res.id ==> ActiveWorkloadKeyDistinct(res, existing[i])
    ensures
      var r := AllocVerifyDomain.MigrateSlot(actor, res, src, dst, existing, new_start_slot, new_end_slot);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        src.id != dst.id &&
        ClusterUpdateValid(src, r.val.fst) &&
        ClusterUpdatePolicy(actor, src, r.val.fst) &&
        ClusterUpdateValid(dst, r.val.snd) &&
        ClusterUpdatePolicy(actor, dst, r.val.snd) &&
        ReservationUpdateValid(res, r.val.trd) &&
        ReservationUpdatePolicy(actor, res, r.val.trd) &&
        ReservationBacking(r.val.trd, r.val.snd) &&
        r.val.trd.cluster_id == dst.id &&
        (forall i :: 0 <= i < |existing| && existing[i].id != res.id ==> NoSlotOverlap(r.val.trd, existing[i]) && ActiveWorkloadKeyDistinct(r.val.trd, existing[i]))
      ))
  {}

  lemma WitnessClusterHeadroom(actor: OperatorPrincipal, c: Cluster)
    requires ClusterValid(c)
    ensures
      var r := AllocVerifyDomain.ClusterHeadroom(actor, c);
      (r.Err? ==> ValidErrorStatus(r.status_code)) &&
      (r.Ok? ==> (
        actor.tenant_id == c.tenant_id &&
        0 <= r.val <= 256 &&
        r.val == EffectiveCapacity(c) - (c.allocated_gpus + c.reserved_gpus)
      ))
  {}
}
