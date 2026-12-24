module AllocVerifyConstitution {
  datatype Role = Scheduler | Lead | Admin
  datatype ClusterTier = Shared | Dedicated
  datatype ClusterStatus = Online | Draining | Maintenance
  datatype BatchStatus = Running | Completed | Preempted
  datatype ReservationStatus = Active | Released | Cancelled

  datatype OperatorPrincipal = OperatorPrincipal(
    id: string,
    tenant_id: string,
    role: Role
  )

  datatype JobSpec = JobSpec(
    gpus: int,
    priority: int,
    power_kw: int
  )

  datatype Cluster = Cluster(
    id: string,
    tenant_id: string,
    tier: ClusterTier,
    status: ClusterStatus,
    capacity_gpus: int,
    allocated_gpus: int,
    reserved_gpus: int,
    power_budget_kw: int,
    power_draw_kw: int,
    max_ramp_kw: int
  )

  datatype BatchRun = BatchRun(
    id: string,
    tenant_id: string,
    cluster_id: string,
    initiator_id: string,
    job_count: int,
    total_gpus: int,
    total_power_kw: int,
    lead_gpus: int,
    critical_count: int,
    status: BatchStatus
  )

  datatype Reservation = Reservation(
    id: string,
    tenant_id: string,
    cluster_id: string,
    owner_id: string,
    workload_key: string,
    start_slot: int,
    end_slot: int,
    gpus: int,
    status: ReservationStatus
  )

  datatype Pair<A, B> = Pair(fst: A, snd: B)
  datatype Triple<A, B, C> = Triple(fst: A, snd: B, trd: C)
  datatype Outcome<T> = Ok(val: T) | Err(status_code: int, code: string)

  predicate ValidErrorStatus(code: int) {
    400 <= code < 500
  }

  function Abs(x: int): int {
    if x < 0 then -x else x
  }

  function EffectiveCapacity(c: Cluster): int {
    if c.tier == Dedicated then c.capacity_gpus else c.capacity_gpus / 2
  }

  predicate JobSpecValid(j: JobSpec) {
    2 <= j.gpus <= 64 &&
    j.gpus % 2 == 0 &&
    1 <= j.priority <= 10 &&
    1 <= j.power_kw <= 50
  }

  predicate AllJobsValid(jobs: seq<JobSpec>) {
    forall i :: 0 <= i < |jobs| ==> JobSpecValid(jobs[i])
  }

  predicate HasAnchorJob(jobs: seq<JobSpec>) {
    exists i :: 0 <= i < |jobs| && jobs[i].priority >= 5
  }

  function SumGpus(jobs: seq<JobSpec>): int {
    if |jobs| == 0 then 0 else jobs[0].gpus + SumGpus(jobs[1..])
  }

  function SumPower(jobs: seq<JobSpec>): int {
    if |jobs| == 0 then 0 else jobs[0].power_kw + SumPower(jobs[1..])
  }

  function CountCritical(jobs: seq<JobSpec>): int {
    if |jobs| == 0 then 0
    else (if jobs[0].priority >= 9 then 1 else 0) + CountCritical(jobs[1..])
  }

  lemma LemmaSumGpusValid(jobs: seq<JobSpec>)
    requires AllJobsValid(jobs)
    ensures 2 * |jobs| <= SumGpus(jobs) <= 64 * |jobs|
    ensures SumGpus(jobs) % 2 == 0
    ensures |jobs| > 0 ==> jobs[0].gpus <= SumGpus(jobs)
  {
    if |jobs| > 0 {
      assert forall i :: 0 <= i < |jobs[1..]| ==> jobs[1..][i] == jobs[i + 1];
      LemmaSumGpusValid(jobs[1..]);
    }
  }

  lemma LemmaSumPowerValid(jobs: seq<JobSpec>)
    requires AllJobsValid(jobs)
    ensures |jobs| <= SumPower(jobs) <= 50 * |jobs|
  {
    if |jobs| > 0 {
      assert forall i :: 0 <= i < |jobs[1..]| ==> jobs[1..][i] == jobs[i + 1];
      LemmaSumPowerValid(jobs[1..]);
    }
  }

  lemma LemmaCountCriticalNonNeg(jobs: seq<JobSpec>)
    ensures 0 <= CountCritical(jobs) <= |jobs|
  {
    if |jobs| > 0 {
      LemmaCountCriticalNonNeg(jobs[1..]);
    }
  }

  predicate ClusterBounds(c: Cluster) {
    0 <= c.capacity_gpus <= 256 &&
    c.capacity_gpus % 2 == 0 &&
    0 <= c.allocated_gpus <= 256 &&
    0 <= c.reserved_gpus <= 256 &&
    0 <= c.power_budget_kw <= 1000 &&
    0 <= c.power_draw_kw <= 1000 &&
    1 <= c.max_ramp_kw <= 200
  }

  predicate ClusterValid(c: Cluster) {
    ClusterBounds(c) &&
    c.allocated_gpus + c.reserved_gpus <= EffectiveCapacity(c) &&
    c.power_draw_kw <= c.power_budget_kw &&
    (c.status == Maintenance ==> (c.allocated_gpus == 0 && c.reserved_gpus == 0 && c.power_draw_kw == 0))
  }

  predicate ClusterInitial(c: Cluster) {
    c.status == Online &&
    c.allocated_gpus == 0 &&
    c.reserved_gpus == 0 &&
    c.power_draw_kw == 0
  }

  predicate ClusterStatusStep(old_s: ClusterStatus, new_s: ClusterStatus) {
    match old_s
    case Online => new_s == Online || new_s == Draining || new_s == Maintenance
    case Draining => new_s == Draining || new_s == Online || new_s == Maintenance
    case Maintenance => new_s == Maintenance || new_s == Online
  }

  predicate ClusterUpdateValid(old_c: Cluster, new_c: Cluster) {
    ClusterValid(new_c) &&
    ClusterStatusStep(old_c.status, new_c.status) &&
    new_c.id == old_c.id &&
    new_c.tenant_id == old_c.tenant_id &&
    (old_c.status == Draining ==> (
      new_c.allocated_gpus <= old_c.allocated_gpus &&
      new_c.reserved_gpus <= old_c.reserved_gpus &&
      new_c.power_draw_kw <= old_c.power_draw_kw
    )) &&
    Abs(new_c.power_draw_kw - old_c.power_draw_kw) <= new_c.max_ramp_kw
  }

  predicate ClusterCreatePolicy(actor: OperatorPrincipal, c: Cluster) {
    actor.tenant_id == c.tenant_id &&
    (actor.role == Lead || actor.role == Admin)
  }

  predicate ClusterUpdatePolicy(actor: OperatorPrincipal, old_c: Cluster, new_c: Cluster) {
    actor.tenant_id == new_c.tenant_id &&
    ((new_c.status == old_c.status &&
      new_c.capacity_gpus == old_c.capacity_gpus &&
      new_c.tier == old_c.tier &&
      new_c.power_budget_kw == old_c.power_budget_kw &&
      new_c.max_ramp_kw == old_c.max_ramp_kw) ||
      actor.role == Lead || actor.role == Admin) &&
    ((new_c.status != Maintenance && old_c.status != Maintenance) || actor.role == Admin)
  }

  predicate BatchBounds(b: BatchRun) {
    1 <= b.job_count <= 4 &&
    2 <= b.total_gpus <= 256 &&
    b.total_gpus % 2 == 0 &&
    1 <= b.total_power_kw <= 200 &&
    2 <= b.lead_gpus <= 64 &&
    b.lead_gpus % 2 == 0 &&
    b.lead_gpus <= b.total_gpus &&
    0 <= b.critical_count <= 1
  }

  predicate BatchValid(b: BatchRun) {
    BatchBounds(b)
  }

  predicate BatchInitial(b: BatchRun) {
    b.status == Running
  }

  predicate BatchStatusStep(old_s: BatchStatus, new_s: BatchStatus) {
    old_s == Running && (new_s == Completed || new_s == Preempted)
  }

  predicate BatchUpdateValid(old_b: BatchRun, new_b: BatchRun) {
    BatchValid(new_b) &&
    BatchStatusStep(old_b.status, new_b.status) &&
    new_b.id == old_b.id &&
    new_b.tenant_id == old_b.tenant_id &&
    new_b.cluster_id == old_b.cluster_id &&
    new_b.initiator_id == old_b.initiator_id &&
    new_b.job_count == old_b.job_count &&
    new_b.total_gpus == old_b.total_gpus &&
    new_b.total_power_kw == old_b.total_power_kw &&
    new_b.lead_gpus == old_b.lead_gpus &&
    new_b.critical_count == old_b.critical_count
  }

  predicate BatchCreatePolicy(actor: OperatorPrincipal, b: BatchRun) {
    actor.tenant_id == b.tenant_id &&
    b.initiator_id == actor.id
  }

  predicate BatchUpdatePolicy(actor: OperatorPrincipal, old_b: BatchRun, new_b: BatchRun) {
    actor.tenant_id == new_b.tenant_id &&
    ((new_b.status == Completed && (actor.id == old_b.initiator_id || actor.role == Lead || actor.role == Admin)) ||
      (new_b.status == Preempted && actor.id != old_b.initiator_id && (actor.role == Lead || actor.role == Admin)))
  }

  predicate BatchBacking(b: BatchRun, c: Cluster) {
    b.tenant_id == c.tenant_id &&
    (b.status != Running || (c.allocated_gpus >= b.total_gpus && c.power_draw_kw >= b.total_power_kw))
  }

  predicate BatchCreateCharge(old_c: Cluster, new_c: Cluster, b: BatchRun) {
    old_c.status == Online &&
    new_c.allocated_gpus == old_c.allocated_gpus + b.total_gpus &&
    new_c.power_draw_kw == old_c.power_draw_kw + b.total_power_kw
  }

  predicate WindowValid(start_slot: int, end_slot: int) {
    0 <= start_slot <= 996 &&
    4 <= end_slot <= 1000 &&
    end_slot > start_slot &&
    end_slot - start_slot <= 128 &&
    start_slot % 4 == 0 &&
    end_slot % 4 == 0
  }

  predicate ReservationValid(r: Reservation) {
    WindowValid(r.start_slot, r.end_slot) &&
    2 <= r.gpus <= 128 &&
    r.gpus % 2 == 0 &&
    1 <= |r.workload_key| <= 64
  }

  predicate ReservationInitial(r: Reservation) {
    r.status == Active
  }

  predicate ReservationStatusStep(old_s: ReservationStatus, new_s: ReservationStatus) {
    old_s == Active && (new_s == Active || new_s == Released || new_s == Cancelled)
  }

  predicate ReservationUpdateValid(old_r: Reservation, new_r: Reservation) {
    ReservationValid(new_r) &&
    ReservationStatusStep(old_r.status, new_r.status) &&
    new_r.id == old_r.id &&
    new_r.tenant_id == old_r.tenant_id &&
    new_r.owner_id == old_r.owner_id &&
    new_r.workload_key == old_r.workload_key &&
    new_r.gpus == old_r.gpus
  }

  predicate ReservationCreatePolicy(actor: OperatorPrincipal, r: Reservation) {
    actor.tenant_id == r.tenant_id &&
    r.owner_id == actor.id
  }

  predicate ReservationUpdatePolicy(actor: OperatorPrincipal, old_r: Reservation, new_r: Reservation) {
    actor.tenant_id == new_r.tenant_id &&
    (actor.id == old_r.owner_id || actor.role == Lead || actor.role == Admin)
  }

  predicate ReservationBacking(r: Reservation, c: Cluster) {
    r.tenant_id == c.tenant_id &&
    (r.status != Active || c.reserved_gpus >= r.gpus)
  }

  predicate NoSlotOverlap(a: Reservation, b: Reservation) {
    (a.id != b.id && a.cluster_id == b.cluster_id && a.status == Active && b.status == Active) ==>
      (a.end_slot <= b.start_slot || b.end_slot <= a.start_slot)
  }

  predicate ActiveWorkloadKeyDistinct(a: Reservation, b: Reservation) {
    (a.id != b.id && a.status == Active && b.status == Active && a.tenant_id == b.tenant_id) ==>
      a.workload_key != b.workload_key
  }

  predicate ReservationTableValid(rs: seq<Reservation>) {
    (forall i :: 0 <= i < |rs| ==> ReservationValid(rs[i])) &&
    (forall i, j :: 0 <= i < |rs| && 0 <= j < |rs| && i != j ==> rs[i].id != rs[j].id) &&
    (forall i, j :: 0 <= i < |rs| && 0 <= j < |rs| ==> NoSlotOverlap(rs[i], rs[j])) &&
    (forall i, j :: 0 <= i < |rs| && 0 <= j < |rs| ==> ActiveWorkloadKeyDistinct(rs[i], rs[j]))
  }
}
